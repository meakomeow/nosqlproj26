from dataclasses import dataclass
from datetime import UTC, datetime

from bson import ObjectId

from app.domain.errors import Forbidden, NotFound
from app.domain.order import to_millis
from app.domain.review import Rating, Review
from app.domain.user import User
from app.repositories.movie_repository import MovieRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.response_cache import ResponseCache, rating_scope
from app.repositories.review_repository import ReviewRepository
from app.repositories.screening_repository import ScreeningRepository
from app.repositories.user_repository import UserRepository


@dataclass
class ReviewWithAuthor:
    review: Review
    author: str  # "Jonas J."


class ReviewService:
    """Reviews by people who saw the movie, once per movie, and average ratings (FR9)."""

    def __init__(
        self,
        reviews: ReviewRepository,
        movies: MovieRepository,
        screenings: ScreeningRepository,
        orders: OrderRepository,
        users: UserRepository,
        cache: ResponseCache,
    ) -> None:
        self.reviews = reviews
        self.movies = movies
        self.screenings = screenings
        self.orders = orders
        self.users = users
        self.cache = cache

    async def add_review(self, user: User, movie_id: ObjectId, rating: int, text: str) -> Review:
        await self.movies.get(movie_id)
        # Attended means a ticket of the user's own paid order was scanned at a screening of the movie.
        screening_ids = await self.screenings.ids_for_movie(movie_id)
        if not await self.orders.has_attended(user.id, screening_ids):
            raise Forbidden("Only people who saw the movie here can review it", code="not_attended")
        review = Review(
            id=ObjectId(),
            user_id=user.id,
            movie_id=movie_id,
            rating=rating,
            text=text,
            created_at=to_millis(datetime.now(UTC)),
        )
        await self.reviews.insert(review)  # the unique index {user_id, movie_id} makes a second one a 409
        await self.cache.clear(rating_scope(movie_id))
        return review

    async def list_reviews(
        self, movie_id: ObjectId, limit: int, before: ObjectId | None = None
    ) -> list[ReviewWithAuthor]:
        await self.movies.get(movie_id)
        after = None
        if before is not None:
            after = await self.reviews.get(before)
            if after.movie_id != movie_id:
                raise NotFound("No such review for this movie", code="review_not_found")
        reviews = await self.reviews.list_for_movie(movie_id, limit, after)
        authors = await self.users.find_by_ids({r.user_id for r in reviews})
        return [
            ReviewWithAuthor(review=r, author=display_name(authors[r.user_id]) if r.user_id in authors else "Former user")
            for r in reviews
        ]

    async def rating(self, movie_id: ObjectId) -> Rating:
        await self.movies.get(movie_id)
        return await self.reviews.rating(movie_id)


def display_name(user: User) -> str:
    """First name and the surname's initial, so reviews don't show full names."""
    return f"{user.name} {user.surname[0]}."
