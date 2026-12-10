from dataclasses import dataclass
from datetime import UTC, datetime

from bson import ObjectId

from app.domain.catalog import Movie
from app.domain.order import Order
from app.domain.review import Review
from app.domain.user import User
from app.repositories.movie_repository import MovieRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.review_repository import ReviewRepository
from app.repositories.user_repository import UserRepository


@dataclass
class AccountExport:
    exported_at: datetime
    user: User
    orders: list[Order]
    reviews: list[Review]
    movie_titles: dict[ObjectId, str]  # of the reviewed movies
    watchlist: list[Movie]


class AccountService:
    """The user's watchlist (FR10) and data export (FR11)."""

    def __init__(
        self, users: UserRepository, movies: MovieRepository, orders: OrderRepository, reviews: ReviewRepository
    ) -> None:
        self.users = users
        self.movies = movies
        self.orders = orders
        self.reviews = reviews

    async def watchlist(self, user_id: ObjectId) -> list[Movie]:
        """The user's watchlist in the order movies were added. Movies deleted since are left out."""
        user = await self.users.get(user_id)
        movies = await self.movies.find_by_ids(set(user.watchlist))
        return [movies[movie_id] for movie_id in user.watchlist if movie_id in movies]

    async def add_to_watchlist(self, user_id: ObjectId, movie_id: ObjectId) -> list[Movie]:
        await self.movies.get(movie_id)
        await self.users.add_to_watchlist(user_id, movie_id)
        return await self.watchlist(user_id)

    async def remove_from_watchlist(self, user_id: ObjectId, movie_id: ObjectId) -> None:
        # Removing a movie that isn't on the list is fine: the result is the same.
        await self.users.remove_from_watchlist(user_id, movie_id)

    async def export(self, user: User) -> AccountExport:
        reviews = await self.reviews.list_for_user(user.id)
        reviewed = await self.movies.find_by_ids({r.movie_id for r in reviews})
        return AccountExport(
            exported_at=datetime.now(UTC),
            user=user,
            orders=await self.orders.list_for_user(user.id),
            reviews=reviews,
            movie_titles={movie_id: movie.title for movie_id, movie in reviewed.items()},
            watchlist=await self.watchlist(user.id),
        )
