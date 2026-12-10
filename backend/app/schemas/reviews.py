from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.domain.review import Rating, Review
from app.schemas.common import RequestModel, example
from app.services.review_service import ReviewWithAuthor


class ReviewIn(RequestModel):
    model_config = example({"rating": 8, "text": "Loved the sound design."})

    rating: int = Field(ge=1, le=10, examples=[8])
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = Field(
        default="", examples=["Loved the sound design."]
    )


class ReviewOut(BaseModel):
    id: str
    movie_id: str
    author: str = Field(description="First name and surname initial")
    rating: int
    text: str
    created_at: datetime

    @classmethod
    def from_review(cls, review: Review, author: str) -> "ReviewOut":
        return cls(
            id=str(review.id),
            movie_id=str(review.movie_id),
            author=author,
            rating=review.rating,
            text=review.text,
            created_at=review.created_at,
        )

    @classmethod
    def from_entry(cls, entry: ReviewWithAuthor) -> "ReviewOut":
        return cls.from_review(entry.review, entry.author)


class RatingOut(BaseModel):
    movie_id: str
    average: float | None = Field(description="Average of all reviews, 1 to 10; null without reviews")
    count: int

    @classmethod
    def from_rating(cls, movie_id: object, rating: Rating) -> "RatingOut":
        return cls(movie_id=str(movie_id), average=rating.average, count=rating.count)
