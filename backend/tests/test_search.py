"""Step 13: full-text movie search in Elasticsearch (FR13)."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest
from bson import ObjectId
from elasticsearch import AsyncElasticsearch, Elasticsearch
from pymongo import AsyncMongoClient

from app.config import settings
from app.dependencies import get_movie_search
from app.main import app
from app.repositories import movie_search
from app.repositories.movie_repository import MovieRepository
from app.repositories.movie_search import MovieSearchIndex
from scripts.reindex import main as reindex
from tests.test_catalog import MOVIE, create_movie

INDEX = settings.elasticsearch_index


@pytest.fixture
def es():
    client = Elasticsearch(settings.elasticsearch_url)
    yield client
    client.close()


def drop_indexes(es) -> None:
    """Delete the alias and every index made for it. Elasticsearch won't delete by alias or wildcard."""
    names = list(es.indices.get(index=f"{INDEX}*"))
    if names:
        es.indices.delete(index=",".join(names))


@pytest.fixture(autouse=True)
def empty_index(es):
    """Every test starts without the index, so the API creates it from the (empty) test database."""
    drop_indexes(es)
    movie_search._ready.discard(INDEX)


def search_index() -> tuple[MovieSearchIndex, Callable[[], Awaitable[None]]]:
    """An index object with its own clients, for calling it directly; await the second value to close them."""
    mongo = AsyncMongoClient(settings.mongo_url, tz_aware=True)
    es_client = AsyncElasticsearch(settings.elasticsearch_url)

    async def close() -> None:
        await es_client.close()
        await mongo.close()

    return MovieSearchIndex(es_client, INDEX, MovieRepository(mongo[settings.mongo_db])), close


def search(client, q: str, **params) -> list[str]:
    res = client.get("/movies/search", params={"q": q, **params})
    assert res.status_code == 200, res.text
    return [m["title"] for m in res.json()]


@pytest.fixture
def catalogue(client, admin) -> dict[str, dict]:
    movies = [
        MOVIE,
        MOVIE | {"title": "Howl's Moving Castle", "genres": ["fantasy"], "description": "A young hatter is cursed.",
                 "cast": [{"name": "Chieko Baishō", "character": "Sophie"}], "directors": ["Hayao Miyazaki"]},
        MOVIE | {"title": "Star Wars", "genres": ["adventure", "sci-fi"], "description": "A farm boy joins a rebellion.",
                 "cast": [], "directors": ["George Lucas"]},
        MOVIE | {"title": "The Godfather", "genres": ["crime"], "description": "A moving story of a crime family.",
                 "cast": [], "directors": ["Francis Ford Coppola"]},
    ]
    return {m["title"]: create_movie(client, admin, **m) for m in movies}


def test_finds_movies_despite_typos_and_unfinished_words(client, catalogue):
    assert search(client, "howls movng") == ["Howl's Moving Castle"]  # a typo in each word
    assert search(client, "godfater") == ["The Godfather"]
    assert search(client, "star wa") == ["Star Wars"]  # the last word is still being typed
    assert search(client, "CASTLE") == ["Howl's Moving Castle"]
    assert search(client, "baisho") == ["Howl's Moving Castle"]  # the cast, without the accent
    assert search(client, "chalamet") == ["Dune: Part Two"]
    assert search(client, "fremen") == ["Dune: Part Two"]  # a word from the description
    assert search(client, "miyazaki fantasy") == ["Howl's Moving Castle"]  # a director and a genre
    assert search(client, "miyazaki crime") == []  # every word has to match
    assert search(client, "   ") == []


def test_title_matches_rank_first_and_genre_filters(client, catalogue):
    # "moving" is in one title and in another movie's description.
    assert search(client, "moving") == ["Howl's Moving Castle", "The Godfather"]
    assert search(client, "moving", genre="crime") == ["The Godfather"]
    assert len(search(client, "sci")) == 2
    assert len(search(client, "sci", limit=1)) == 1


def test_results_are_full_movies_from_mongodb(client, catalogue):
    res = client.get("/movies/search", params={"q": "dune"})
    assert res.json() == [catalogue["Dune: Part Two"]]


def test_saving_a_movie_updates_the_index(client, admin, catalogue):
    movie = catalogue["Star Wars"]
    url = f"/admin/movies/{movie['id']}"
    res = client.put(url, json=MOVIE | {"title": "Toy Story", "genres": ["family"], "version": 1}, headers=admin)
    assert res.status_code == 200, res.text
    assert search(client, "toy") == ["Toy Story"]
    assert search(client, "star") == []

    assert client.delete(url, headers=admin).status_code == 204
    assert search(client, "toy") == []


def test_a_missing_index_is_rebuilt_from_mongodb(client, es, catalogue):
    assert search(client, "dune") == ["Dune: Part Two"]
    drop_indexes(es)  # wiped while the API runs
    assert search(client, "dune") == ["Dune: Part Two"]
    assert es.count(index=INDEX)["count"] == 4


def test_an_index_left_half_filled_is_never_used(client, es, catalogue):
    """A build that timed out or was stopped can leave an index behind. Only the alias counts:
    without it the index is built again, and the leftover isn't searched."""
    drop_indexes(es)
    movie_search._ready.discard(INDEX)
    es.indices.create(index=INDEX, settings=movie_search.SETTINGS, mappings=movie_search.MAPPINGS)  # empty
    es.indices.create(index=f"{INDEX}-leftover", settings=movie_search.SETTINGS, mappings=movie_search.MAPPINGS)

    assert search(client, "dune") == ["Dune: Part Two"]
    assert es.indices.exists_alias(name=INDEX)
    behind_alias = list(es.indices.get_alias(name=INDEX))
    assert len(behind_alias) == 1 and behind_alias[0].startswith(f"{INDEX}-")
    assert es.count(index=INDEX)["count"] == 4


def test_a_cancelled_build_leaves_nothing_that_looks_ready(client, es, catalogue, monkeypatch):
    drop_indexes(es)
    movie_search._ready.discard(INDEX)

    async def stopped_midway(self, *args):
        raise asyncio.CancelledError  # as when the API shuts down during the startup fill

    async def build_twice() -> int:
        index, close = search_index()
        try:
            with monkeypatch.context() as patch:
                patch.setattr(MovieSearchIndex, "fill", stopped_midway)
                with pytest.raises(asyncio.CancelledError):
                    await index.ensure()
            assert INDEX not in movie_search._ready
            assert not await index.es.indices.exists_alias(name=INDEX)
            assert list(await index.es.indices.get(index=f"{INDEX}*")) == []  # cleaned up
            return len(await index.search("dune", None, 10))
        finally:
            await close()

    assert asyncio.run(build_twice()) == 1


def test_a_search_waits_for_a_build_in_progress(client, es, catalogue, monkeypatch):
    drop_indexes(es)
    movie_search._ready.discard(INDEX)
    fill = MovieSearchIndex.fill

    async def slow_fill(self, *args):
        await asyncio.sleep(0.5)
        await fill(self, *args)

    monkeypatch.setattr(MovieSearchIndex, "fill", slow_fill)

    async def search_during_build() -> list[ObjectId]:
        index, close = search_index()
        try:
            # Like the startup fill still running when a user's first search arrives.
            building = asyncio.create_task(index.ensure())
            await asyncio.sleep(0.2)  # the new index exists, but nothing is in it yet
            found = await index.search("dune", None, 10)
            await building
            return found
        finally:
            await close()

    assert asyncio.run(search_during_build()) == [ObjectId(catalogue["Dune: Part Two"]["id"])]


def test_an_older_save_never_overwrites_a_newer_one(client, es, catalogue):
    """Two saves of one movie can reach Elasticsearch out of order; the movie's version decides."""
    movie_id = catalogue["Howl's Moving Castle"]["id"]

    async def put(title: str, version: int) -> None:
        mongo = AsyncMongoClient(settings.mongo_url, tz_aware=True)
        async with AsyncElasticsearch(settings.elasticsearch_url) as es_client:
            index = MovieSearchIndex(es_client, INDEX, MovieRepository(mongo[settings.mongo_db]))
            movie = await index.movies.get(ObjectId(movie_id))
            await index.put(replace(movie, title=title, version=version))
        await mongo.close()

    asyncio.run(put("Version Three", 3))
    asyncio.run(put("Version Two", 2))  # arrives late
    assert es.get(index=INDEX, id=movie_id)["_source"]["title"] == "Version Three"


def test_search_down_is_503_but_saving_a_movie_still_works(client, admin):
    async def broken():
        unreachable = AsyncElasticsearch("http://127.0.0.1:1", max_retries=0, request_timeout=1)
        yield MovieSearchIndex(unreachable, "movies_unreachable", MovieRepository(app.state.dbs.mongo))
        await unreachable.close()

    assert search(client, "dune") == []  # the (empty) index exists before Elasticsearch "goes down"
    app.dependency_overrides[get_movie_search] = broken
    try:
        res = client.get("/movies/search", params={"q": "dune"})
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "search_unavailable"
        assert client.post("/admin/movies", json=MOVIE, headers=admin).status_code == 201
    finally:
        app.dependency_overrides.pop(get_movie_search)
    # Back up: the movie saved meanwhile is in MongoDB but not in the index, until a reindex.
    assert search(client, "dune") == []

    asyncio.run(reindex())
    assert search(client, "dune") == ["Dune: Part Two"]


def test_query_is_required_and_limited(client):
    assert client.get("/movies/search").status_code == 422
    assert client.get("/movies/search", params={"q": "x" * 101}).status_code == 422
    assert client.get("/movies/search", params={"q": "dune", "limit": 51}).status_code == 422
