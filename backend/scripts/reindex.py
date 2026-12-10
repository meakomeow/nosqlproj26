"""Rebuild the movie search index from MongoDB (FR13).

    docker compose exec backend python -m scripts.reindex

The API keeps the index up to date when it saves a movie. Run this after a movie was saved while
Elasticsearch was down, or after changing the index mappings.
"""

import asyncio

from elasticsearch import AsyncElasticsearch
from pymongo import AsyncMongoClient

from app.config import settings
from app.repositories.movie_repository import MovieRepository
from app.repositories.movie_search import MovieSearchIndex, client_options


async def main() -> None:
    mongo = AsyncMongoClient(settings.mongo_url, tz_aware=True)
    es = AsyncElasticsearch(**client_options(settings))
    try:
        index = MovieSearchIndex(es, settings.elasticsearch_index, MovieRepository(mongo[settings.mongo_db]))
        count = await index.rebuild()
        print(f"Indexed {count} movies in '{settings.elasticsearch_index}'")
    finally:
        await es.close()
        await mongo.close()


if __name__ == "__main__":
    asyncio.run(main())
