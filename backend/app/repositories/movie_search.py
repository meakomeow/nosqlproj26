"""The Elasticsearch index of movies, for full-text search with typo tolerance (FR13).

MongoDB stays the source of truth. The index only answers "which movies match", and the API then
reads those movies from MongoDB, so a search never shows outdated details.

Each document carries the movie's ``version`` as an external Elasticsearch version. If two saves
of the same movie reach the index out of order, Elasticsearch keeps the newer one and refuses the
older one, the same way optimistic locking protects the movie in MongoDB.

The configured index name is an alias. The movies live in an index named after it with a random
suffix, and the alias is pointed at that index only once it's completely filled. So if the alias
exists, a full index is behind it: a fill that timed out, failed or was cancelled leaves at most an
index nothing points at, and the next call builds again instead of searching a half-empty index.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any, TypeVar
from uuid import uuid4
from weakref import WeakKeyDictionary

from bson import ObjectId
from elastic_transport import TransportError
from elasticsearch import ApiError, AsyncElasticsearch, NotFoundError
from elasticsearch.helpers import async_bulk

from app.config import Settings
from app.domain.catalog import Movie
from app.repositories.movie_repository import MovieRepository

log = logging.getLogger(__name__)
T = TypeVar("T")

# Aliases known to point at a filled index, per process, so most calls skip the check.
_ready: set[str] = set()

# One build per alias at a time, so a caller waits for a build in progress instead of searching
# the index while it fills. Kept per event loop, since an asyncio lock can't be shared between loops.
_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = WeakKeyDictionary()


def _build_lock(alias: str) -> asyncio.Lock:
    return _locks.setdefault(asyncio.get_running_loop(), {}).setdefault(alias, asyncio.Lock())

# Lowercase and drop accents, so "Klaipeda" finds "Klaipėda" and "AMELIE" finds "Amélie".
SETTINGS = {
    "number_of_shards": 1,
    "number_of_replicas": 0,  # one node: a replica could never be placed
    "analysis": {
        "analyzer": {
            "folded": {"type": "custom", "tokenizer": "standard", "filter": ["lowercase", "asciifolding"]},
        },
    },
}

_TEXT = {"type": "text", "analyzer": "folded", "copy_to": "everything"}

MAPPINGS = {
    "dynamic": "strict",
    "properties": {
        "title": _TEXT,
        "description": _TEXT,
        "genres": {**_TEXT, "fields": {"keyword": {"type": "keyword"}}},
        "cast": _TEXT,  # actors and their characters
        "directors": _TEXT,
        "release_date": {"type": "date"},
        # All the text fields together, so "nolan drama" can match a director and a genre.
        "everything": {"type": "text", "analyzer": "folded"},
    },
}

# Title matches count most, then people and genres, then words from the description.
FIELDS = ["title^4", "cast^2", "directors^2", "genres^2", "description"]


def client_options(settings: Settings) -> dict[str, Any]:
    return {
        "hosts": [settings.elasticsearch_url],
        "request_timeout": settings.elasticsearch_timeout_seconds,
        # One node: retrying a refused connection only makes a failing request slower.
        "max_retries": 0,
    }


def is_search_down(exc: Exception) -> bool:
    """Whether ``exc`` means Elasticsearch is unreachable or not ready, rather than a bad request."""
    if isinstance(exc, (TransportError, OSError, TimeoutError)):
        return True
    return isinstance(exc, ApiError) and exc.meta.status >= 500


def index_missing(exc: Exception) -> bool:
    return isinstance(exc, NotFoundError) and exc.error == "index_not_found_exception"


def to_document(movie: Movie) -> dict[str, Any]:
    return {
        "title": movie.title,
        "description": movie.description,
        "genres": movie.genres,
        "cast": [part for m in movie.cast for part in (m.name, m.character) if part],
        "directors": movie.directors,
        "release_date": movie.release_date.isoformat(),
    }


class MovieSearchIndex:
    def __init__(self, es: AsyncElasticsearch, index: str, movies: MovieRepository) -> None:
        self.es = es
        self.index = index
        self.movies = movies

    async def ensure(self) -> None:
        """Build the index from MongoDB if the alias doesn't point at one yet.

        This makes a new or wiped Elasticsearch catch up by itself on first use.
        """
        if self.index in _ready:
            return
        async with _build_lock(self.index):
            if self.index in _ready:  # built while this call waited
                return
            if not await self.es.indices.exists_alias(name=self.index):
                await self._build()
            _ready.add(self.index)

    async def rebuild(self) -> int:
        """Build a new index from MongoDB and switch the alias to it. Returns the number of movies indexed.

        Searches keep using the old index until the new one is complete.
        """
        async with _build_lock(self.index):
            await self._build()
            _ready.add(self.index)
        return (await self.es.count(index=self.index))["count"]

    async def _build(self) -> None:
        name = f"{self.index}-{uuid4().hex}"
        try:
            await self.es.indices.create(index=name, settings=SETTINGS, mappings=MAPPINGS)
            await self.fill(name)
            await self._point_alias_at(name)
        except BaseException:
            # Nothing points at this index, so leaving it would do no harm; it would only take space.
            # BaseException and shield: a cancelled build (at shutdown) cleans up too.
            with suppress(Exception):
                await asyncio.shield(self.es.indices.delete(index=name, ignore_unavailable=True))
            raise
        # Movies saved during the fill went to the old index (or nowhere, if there was none), and
        # MongoDB has them all, so fill again. Each movie's version makes repeats harmless.
        try:
            await self.fill(name)
        except Exception:
            # The index is complete as of the first fill, so it stays in use.
            log.warning("Couldn't index movies saved during the build; run scripts.reindex", exc_info=True)

    async def _point_alias_at(self, name: str) -> None:
        """Move the alias to ``name`` and delete the index it pointed at, in one atomic step.

        Only the index behind the alias is replaced: an index another process is still filling
        isn't touched, so its build can finish. An index named like the alias is one this code
        made before it used an alias, and it goes too, since the alias needs its name.
        """
        try:
            old = list(await self.es.indices.get_alias(name=self.index))
        except NotFoundError:
            old = []
        if not old and await self.es.indices.exists(index=self.index):
            old = [self.index]
        actions: list[dict[str, Any]] = [{"remove_index": {"index": index}} for index in old if index != name]
        actions.append({"add": {"index": name, "alias": self.index}})
        await self.es.indices.update_aliases(actions=actions)

    async def fill(self, index: str) -> None:
        """Index every movie in MongoDB into ``index``."""
        movies = await self.movies.list()
        actions = (self._action(movie, index) for movie in movies)
        # A version conflict means a newer copy got there first, which is fine.
        _, errors = await async_bulk(self.es, actions, raise_on_error=False, refresh=True)
        failed = [e for e in errors if next(iter(e.values())).get("status") != 409]
        if failed:
            raise RuntimeError(f"{len(failed)} movies couldn't be indexed: {failed[:3]}")

    def _action(self, movie: Movie, index: str) -> dict[str, Any]:
        return {
            "_index": index,
            "_id": str(movie.id),
            "_version": movie.version,
            "_version_type": "external",
            "_source": to_document(movie),
        }

    async def _run(self, call: Callable[[], Awaitable[T]]) -> T:
        """Run ``call`` on the index, creating the index first if it's missing.

        If the index was deleted while the API runs (by hand, or by another process switching the
        alias at the same moment), it's built again and ``call`` is retried once.
        """
        await self.ensure()
        try:
            return await call()
        except NotFoundError as exc:
            if not index_missing(exc):
                raise
            _ready.discard(self.index)
            await self.ensure()
            return await call()

    async def put(self, movie: Movie) -> None:
        """Add or replace a movie, searchable at once. Movies change rarely, so refreshing is cheap."""

        async def index() -> None:
            try:
                await self.es.index(
                    index=self.index,
                    id=str(movie.id),
                    document=to_document(movie),
                    version=movie.version,
                    version_type="external",
                    refresh=True,
                    # Without the alias, Elasticsearch would make a plain index with guessed
                    # mappings; this fails instead, so _run builds the index properly.
                    require_alias=True,
                )
            except ApiError as exc:
                if exc.meta.status != 409:  # 409: the index already has this or a newer version
                    raise

        await self._run(index)

    async def remove(self, movie_id: ObjectId) -> None:
        async def delete() -> None:
            try:
                await self.es.delete(index=self.index, id=str(movie_id), refresh=True)
            except NotFoundError as exc:
                if index_missing(exc):
                    raise  # let _run create the index; the movie is gone from MongoDB, so it stays out

        await self._run(delete)

    async def search(self, text: str, genre: str | None, limit: int) -> list[ObjectId]:
        """Ids of the best matching movies, best first.

        Every word must appear in some field, one or two letters off at most ("brokn rivr"). The
        last word may also be unfinished ("glass hor"), so results show up while typing. Which field
        matched only changes the order: a title match ranks above a description match.
        """
        words = {
            "query": text,
            "fuzziness": "AUTO:4,8",  # no typos in words under 4 letters, 1 up to 7, then 2
            "prefix_length": 1,  # a typo in the first letter is rare, and this keeps it fast
        }
        query: dict[str, Any] = {
            "bool": {
                "must": {
                    "bool": {
                        "should": [
                            {"match": {"everything": {**words, "operator": "and"}}},
                            # Fuzziness doesn't apply to the unfinished last word, hence both.
                            {"match_bool_prefix": {"everything": {**words, "operator": "and"}}},
                        ],
                    }
                },
                "should": [
                    {"multi_match": {**words, "fields": FIELDS}},
                    {"multi_match": {**words, "type": "bool_prefix", "fields": FIELDS}},
                ],
            }
        }
        if genre:
            query["bool"]["filter"] = {"term": {"genres.keyword": genre}}
        res = await self._run(lambda: self.es.search(index=self.index, query=query, size=limit, source=False))
        return [ObjectId(hit["_id"]) for hit in res["hits"]["hits"]]
