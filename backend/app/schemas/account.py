from datetime import datetime

from pydantic import BaseModel

from app.schemas.orders import OrderOut
from app.schemas.users import UserOut
from app.services.account_service import AccountExport


class WatchlistMovie(BaseModel):
    id: str
    title: str


class ExportedReview(BaseModel):
    movie_id: str
    movie_title: str | None
    rating: int
    text: str
    created_at: datetime


class AccountExportOut(BaseModel):
    """Everything the system keeps about the user (FR11)."""

    exported_at: datetime
    profile: UserOut
    orders: list[OrderOut]
    reviews: list[ExportedReview]
    watchlist: list[WatchlistMovie]

    @classmethod
    def from_export(cls, export: AccountExport) -> "AccountExportOut":
        return cls(
            exported_at=export.exported_at,
            profile=UserOut.from_user(export.user),
            orders=[OrderOut.from_order(o) for o in export.orders],
            reviews=[
                ExportedReview(
                    movie_id=str(r.movie_id),
                    movie_title=export.movie_titles.get(r.movie_id),
                    rating=r.rating,
                    text=r.text,
                    created_at=r.created_at,
                )
                for r in export.reviews
            ],
            watchlist=[WatchlistMovie(id=str(m.id), title=m.title) for m in export.watchlist],
        )
