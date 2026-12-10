from datetime import UTC, datetime, time
from typing import Any

from app.domain.catalog import AgeRating, CastMember, Movie
from app.repositories.base import VersionedRepository


class MovieRepository(VersionedRepository[Movie]):
    collection_name = "movies"
    entity_name = "movie"

    def to_entity(self, doc: dict[str, Any]) -> Movie:
        return Movie(
            id=doc["_id"],
            title=doc["title"],
            description=doc["description"],
            genres=doc["genres"],
            duration_min=doc["duration_min"],
            age_rating=AgeRating(doc["age_rating"]),
            release_date=doc["release_date"].date(),
            languages=doc["languages"],
            poster_url=doc.get("poster_url"),
            cast=[CastMember(**member) for member in doc["cast"]],
            directors=doc["directors"],
            version=doc["version"],
        )

    def to_document(self, movie: Movie) -> dict[str, Any]:
        return {
            "_id": movie.id,
            "title": movie.title,
            "description": movie.description,
            "genres": movie.genres,
            "duration_min": movie.duration_min,
            "age_rating": movie.age_rating.value,
            # MongoDB has no date-only type: store midnight UTC.
            "release_date": datetime.combine(movie.release_date, time(), tzinfo=UTC),
            "languages": movie.languages,
            "poster_url": movie.poster_url,
            "cast": [{"name": m.name, "character": m.character} for m in movie.cast],
            "directors": movie.directors,
            "version": movie.version,
        }

    async def list(self, genre: str | None = None) -> list[Movie]:
        query = {"genres": genre} if genre else {}
        return await self.find_many(query, sort=[("release_date", -1), ("title", 1)])
