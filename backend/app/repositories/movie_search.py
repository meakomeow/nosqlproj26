"""The Elasticsearch index of movies, for full-text search with typo tolerance (FR13).

MongoDB stays the source of truth. The index only answers "which movies match", and the API then
reads those movies from MongoDB, so a search never shows outdated details.

Each document carries the movie's ``version`` as an external Elasticsearch version. If two saves
of the same movie reach the index out of order, Elasticsearch keeps the newer one and refuses the
older one, the same way optimistic locking protects the movie in MongoDB.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from bson import ObjectId
from elastic_transport import TransportError
from elasticsearch import ApiError, AsyncElasticsearch, NotFoundError
from elasticsearch.helpers import async_bulk

from app.config import Settings
from app.domain.catalog import Movie
from app.repositories.movie_repository import MovieRepository

log = logging.getLogger(__name__)
T = TypeVar("T")

# Indexes that exist and were filled, per process, so most calls skip the check.
_ready: set[str] = set()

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
        """Create the index if it's missing and fill it from MongoDB.

        This makes a new or wiped Elasticsearch catch up by itself on first use.
        """
        if self.index in _ready:
            return
        if not await self.es.indices.exists(index=self.index):
            try:
                await self.es.indices.create(index=self.index, settings=SETTINGS, mappings=MAPPINGS)
            except ApiError as exc:
                # Another request created it first; it fills the index too, and a second fill is harmless.
                if exc.error != "resource_already_exists_exception":
                    raise
            try:
                await self.fill()
            except Exception:
                # An empty index would look ready; without it the next call tries again.
                await self.es.indices.delete(index=self.index, ignore_unavailable=True)
                raise
        _ready.add(self.index)

    async def rebuild(self) -> int:
        """Delete the index and build it again from MongoDB. Returns the number of movies indexed."""
        _ready.discard(self.index)
        await self.es.indices.delete(index=self.index, ignore_unavailable=True)
        await self.ensure()
        return (await self.es.count(index=self.index))["count"]

    async def fill(self) -> None:
        movies = await self.movies.list()
        actions = (self._action(movie) for movie in movies)
        # A version conflict means a newer copy got there first, which is fine.
        _, errors = await async_bulk(self.es, actions, raise_on_error=False, refresh=True)
        failed = [e for e in errors if next(iter(e.values())).get("status") != 409]
        if failed:
            raise RuntimeError(f"{len(failed)} movies couldn't be indexed: {failed[:3]}")

    def _action(self, movie: Movie) -> dict[str, Any]:
        return {
            "_index": self.index,
            "_id": str(movie.id),
            "_version": movie.version,
            "_version_type": "external",
            "_source": to_document(movie),
        }

    async def _run(self, call: Callable[[], Awaitable[T]]) -> T:
        """Run ``call`` on the index, creating the index first if it's missing.

        If the index was deleted while the API runs (by ``scripts.reindex`` or by hand), it's
        created and filled again and ``call`` is retried once.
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
