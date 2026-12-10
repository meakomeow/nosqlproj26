"""Movie reviews and ratings (FR9)."""

from dataclasses import dataclass
from datetime import datetime

from bson import ObjectId


@dataclass
class Review:
    id: ObjectId
    user_id: ObjectId
    movie_id: ObjectId
    rating: int  # 1 to 10
    text: str
    created_at: datetime


@dataclass
class Rating:
    """A movie's average rating. ``average`` is None while it has no reviews."""

    average: float | None
    count: int
