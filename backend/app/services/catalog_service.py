import logging
from dataclasses import replace
from datetime import UTC, datetime

from bson import ObjectId

from app.domain.catalog import Cinema, Format, Hall, Movie, Row
from app.domain.errors import Conflict, ServiceUnavailable
from app.domain.screening import ScreeningStatus
from app.repositories.cinema_repository import CinemaRepository
from app.repositories.hall_repository import HallRepository
from app.repositories.movie_repository import MovieRepository
from app.repositories.movie_search import MovieSearchIndex, is_search_down
from app.repositories.response_cache import ResponseCache
from app.repositories.screening_repository import ScreeningRepository

log = logging.getLogger(__name__)


class CatalogService:
    """Cinemas, halls and movies (FR2, FR3).

    Updates use optimistic locking (see ``VersionedRepository``). Every change clears the
    response cache, because cached schedules and movie pages show these names and details.

    Deleting refuses while something still refers to the document (a cinema's halls, a hall's or
    movie's screenings). That check and the delete are two steps, so a screening added in between
    could be left behind; admins rarely delete, so this is accepted rather than locked against.

    Saving a movie also updates the search index (FR13). The index is optional: if Elasticsearch is
    down the save still succeeds, and ``python -m scripts.reindex`` brings the index up to date.
    """

    def __init__(
        self,
        cinemas: CinemaRepository,
        halls: HallRepository,
        movies: MovieRepository,
        screenings: ScreeningRepository,
        cache: ResponseCache,
        search: MovieSearchIndex | None = None,
    ) -> None:
        self.cinemas = cinemas
        self.halls = halls
        self.movies = movies
        self.screenings = screenings
        self.cache = cache
        self.search = search

    # Cinemas

    async def list_cinemas(self, city: str | None = None) -> list[Cinema]:
        return await self.cinemas.list(city)

    async def get_cinema(self, cinema_id: ObjectId) -> Cinema:
        return await self.cinemas.get(cinema_id)

    async def create_cinema(self, cinema: Cinema) -> Cinema:
        await self.cinemas.insert(cinema)
        await self.cache.clear()
        return cinema

    async def update_cinema(self, cinema: Cinema, read_version: int) -> Cinema:
        updated = await self.cinemas.update(cinema, read_version)
        await self.cache.clear()
        return updated

    async def delete_cinema(self, cinema_id: ObjectId) -> None:
        if await self.halls.exists({"cinema_id": cinema_id}):
            raise Conflict("Delete the cinema's halls first", code="cinema_has_halls")
        await self.cinemas.delete(cinema_id)
        await self.cache.clear()

    # Halls

    async def list_halls(self, cinema_id: ObjectId) -> list[Hall]:
        await self.cinemas.get(cinema_id)  # 404 for an unknown cinema rather than an empty list
        return await self.halls.list_for_cinema(cinema_id)

    async def get_hall(self, hall_id: ObjectId) -> Hall:
        return await self.halls.get(hall_id)

    async def create_hall(self, hall: Hall) -> Hall:
        hall.validate_layout()
        await self.cinemas.get(hall.cinema_id)
        await self.halls.insert(hall)
        await self.cache.clear()
        return hall

    async def update_hall(
        self, hall_id: ObjectId, *, name: str, formats: list[Format], layout: list[Row], read_version: int
    ) -> Hall:
        # A hall stays in its cinema; everything else can change.
        current = await self.halls.get(hall_id)
        hall = replace(current, name=name, formats=formats, layout=layout)
        hall.validate_layout()
        if hall.seats() == current.seats():
            updated = await self.halls.update(hall, read_version)
        else:
            updated = await self._update_seats(hall, current, read_version)
        await self.cache.clear()
        return updated

    async def _update_seats(self, hall: Hall, current: Hall, read_version: int) -> Hall:
        """Save a hall whose seats change, which only works while it has no upcoming screenings.

        Seat maps, holds and sold tickets of upcoming screenings refer to the current seats.
        """
        busy = Conflict("The hall has upcoming screenings; its seats can't change", code="hall_has_screenings")
        if await self.screenings.exists(
            {"hall_id": hall.id, "status": ScreeningStatus.SCHEDULED.value, "ends_at": {"$gt": datetime.now(UTC)}}
        ):
            raise busy
        # The check above and the update are two steps. A screening added in between first bumps
        # the hall's counter, so the update below then matches nothing and fails.
        try:
            return await self.halls.update(hall, read_version, self.halls.no_screening_added_since(current))
        except Conflict as exc:
            if exc.code == "version_conflict" and exc.details["current_version"] == read_version:
                raise busy from None  # the version is fine, so it was the counter
            raise

    async def delete_hall(self, hall_id: ObjectId) -> None:
        if await self.screenings.exists({"hall_id": hall_id}):
            raise Conflict("The hall has screenings", code="hall_has_screenings")
        await self.halls.delete(hall_id)
        await self.cache.clear()

    # Movies

    async def list_movies(self, genre: str | None = None) -> list[Movie]:
        return await self.movies.list(genre)

    async def get_movie(self, movie_id: ObjectId) -> Movie:
        return await self.movies.get(movie_id)

    async def search_movies(self, text: str, genre: str | None = None, limit: int = 10) -> list[Movie]:
        """Movies matching ``text``, best first. Elasticsearch finds them, MongoDB has their details."""
        if self.search is None:
            raise ServiceUnavailable("Search isn't set up", code="search_unavailable")
        try:
            ids = await self.search.search(text, genre, limit)
        except Exception as exc:
            if is_search_down(exc):
                raise ServiceUnavailable("Search isn't reachable; try again shortly", code="search_unavailable") from exc
            raise
        found = await self.movies.find_by_ids(set(ids))
        # A movie deleted a moment ago can still be in the index; skip it.
        return [found[id_] for id_ in ids if id_ in found]

    async def _update_index(self, movie: Movie | None = None, deleted: ObjectId | None = None) -> None:
        if self.search is None:
            return
        try:
            if movie is not None:
                await self.search.put(movie)
            elif deleted is not None:
                await self.search.remove(deleted)
        except Exception:
            # MongoDB has the change; only search is behind until the next reindex.
            log.warning("Couldn't update the search index; run scripts.reindex once it's back", exc_info=True)

    async def create_movie(self, movie: Movie) -> Movie:
        await self.movies.insert(movie)
        await self.cache.clear()
        await self._update_index(movie)
        return movie

    async def update_movie(self, movie: Movie, read_version: int) -> Movie:
        # Changing the duration doesn't move existing screenings: their end and slots were
        # computed when they were scheduled.
        updated = await self.movies.update(movie, read_version)
        await self.cache.clear()
        await self._update_index(updated)
        return updated

    async def delete_movie(self, movie_id: ObjectId) -> None:
        if await self.screenings.exists({"movie_id": movie_id}):
            raise Conflict("The movie has screenings", code="movie_has_screenings")
        await self.movies.delete(movie_id)
        await self.cache.clear()
        await self._update_index(deleted=movie_id)
