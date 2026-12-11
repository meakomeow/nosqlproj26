"""Analytics reports over the ClickHouse ``events`` table (FR12).

Sales numbers are net: refunds are subtracted in the period they happened. Each query is one
aggregation over the wide events table; names are looked up in MongoDB only for the rows shown.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from bson import ObjectId
from bson.errors import InvalidId

from app.repositories.cinema_repository import CinemaRepository
from app.domain.errors import ServiceUnavailable
from app.repositories.event_store import CLICKHOUSE_DOWN, EventStore
from app.repositories.hall_repository import HallRepository
from app.repositories.movie_repository import MovieRepository
from app.schemas.reports import (
    AudienceReport,
    AudienceRow,
    FunnelReport,
    OccupancyBy,
    OccupancyReport,
    OccupancyRow,
    PopularGenre,
    PopularMovie,
    PopularReport,
    Period,
    RegistrationReport,
    RegistrationRow,
    SalesGroup,
    SalesReport,
    SalesRow,
    SeatTypeShare,
    TicketPriceReport,
)

# Net tickets and revenue: purchases minus refunds.
NET_TICKETS = "toInt64(sumIf(tickets, event_type = 'purchase')) - toInt64(sumIf(tickets, event_type = 'refund'))"
NET_REVENUE = "sumIf(amount, event_type = 'purchase') - sumIf(amount, event_type = 'refund')"
IN_TIME_RANGE = "event_time >= toDateTime64({start:String}, 3, 'UTC') AND event_time < toDateTime64({end:String}, 3, 'UTC')"
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _oid(value: str) -> ObjectId | None:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def _percent(part: float, whole: float) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


class ReportService:
    def __init__(
        self,
        store: Callable[[], Awaitable[EventStore]],
        movies: MovieRepository,
        cinemas: CinemaRepository,
        halls: HallRepository,
        timezone: ZoneInfo,
    ) -> None:
        self._store = store
        self.movies = movies
        self.cinemas = cinemas
        self.halls = halls
        self.timezone = timezone
        # The time zone comes from settings, never from a request, so it's safe in the SQL text.
        self.tz = str(timezone).replace("'", "")

    def default_range(self, days: int = 90) -> tuple[date, date]:
        today = datetime.now(self.timezone).date()
        return today - timedelta(days=days - 1), today

    def _bounds(self, date_from: date, date_to: date) -> dict[str, str]:
        """Parameters for ``IN_TIME_RANGE``: local whole days, as UTC times."""
        start = datetime.combine(date_from, time(), tzinfo=self.timezone).astimezone(UTC)
        end = datetime.combine(date_to + timedelta(days=1), time(), tzinfo=self.timezone).astimezone(UTC)
        fmt = "%Y-%m-%d %H:%M:%S.%f"
        return {"start": start.strftime(fmt)[:-3], "end": end.strftime(fmt)[:-3]}

    def _period_sql(self, period: Period) -> str:
        return {
            Period.DAY: f"toDate(event_time, '{self.tz}')",
            Period.WEEK: f"toMonday(event_time, '{self.tz}')",
            Period.MONTH: f"toStartOfMonth(event_time, '{self.tz}')",
        }[period]

    async def _rows(self, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        store = await self._store()  # 503 if ClickHouse can't be reached
        try:
            return await store.rows(sql, params)
        except CLICKHOUSE_DOWN as exc:
            raise ServiceUnavailable(
                "The analytics database isn't answering; try again shortly", code="analytics_unavailable"
            ) from exc

    async def _titles(self, ids: set[str]) -> dict[str, str]:
        oids = {oid for oid in map(_oid, ids) if oid}
        return {str(k): m.title for k, m in (await self.movies.find_by_ids(oids)).items()}

    def _range(self, date_from: date, date_to: date) -> dict[str, Any]:
        return {"date_from": date_from, "date_to": date_to, "timezone": self.tz}

    # 1. Tickets sold and revenue by period, cinema and movie

    async def sales(self, date_from: date, date_to: date, period: Period, group_by: SalesGroup) -> SalesReport:
        key = {SalesGroup.NONE: "''", SalesGroup.CINEMA: "cinema_id", SalesGroup.MOVIE: "movie_id"}[group_by]
        rows = await self._rows(
            f"""
            SELECT {self._period_sql(period)} AS period, {key} AS key,
                   {NET_TICKETS} AS tickets, {NET_REVENUE} AS revenue
            FROM events
            WHERE event_type IN ('purchase', 'refund') AND {IN_TIME_RANGE}
            GROUP BY period, key
            ORDER BY period, revenue DESC
            """,
            self._bounds(date_from, date_to),
        )
        names: dict[str, str] = {}
        keys = {r["key"] for r in rows}
        if group_by is SalesGroup.MOVIE:
            names = await self._titles(keys)
        elif group_by is SalesGroup.CINEMA:
            found = await self.cinemas.find_by_ids({oid for oid in map(_oid, keys) if oid})
            names = {str(k): c.name for k, c in found.items()}
        return SalesReport(
            **self._range(date_from, date_to),
            period=period,
            group_by=group_by,
            rows=[
                SalesRow(
                    period=r["period"],
                    key=r["key"] or None,
                    name=names.get(r["key"]),
                    tickets=r["tickets"],
                    revenue=r["revenue"],
                )
                for r in rows
            ],
        )

    # 2. Occupancy by screening, hall, weekday and time of day

    async def occupancy(self, date_from: date, date_to: date, by: OccupancyBy) -> OccupancyReport:
        """Share of seats sold, for screenings that start in the range and weren't cancelled."""
        key, label = {
            OccupancyBy.SCREENING: ("screening_id", "toString(starts_at)"),
            OccupancyBy.HALL: ("hall_id", "hall_id"),
            OccupancyBy.WEEKDAY: (f"toString(toDayOfWeek(starts_at, 0, '{self.tz}'))", "''"),
            OccupancyBy.HOUR: (f"toString(toHour(starts_at, '{self.tz}'))", "''"),
        }[by]
        rows = await self._rows(
            f"""
            SELECT {key} AS key, any({label}) AS label, count() AS screenings,
                   toInt64(sum(capacity)) AS seats, toInt64(sum(sold)) AS sold
            FROM (
                SELECT screening_id, any(hall_id) AS hall_id, max(hall_capacity) AS capacity,
                       max(screening_starts_at) AS starts_at, {NET_TICKETS} AS sold
                FROM events
                WHERE event_type IN ('screening_scheduled', 'screening_cancelled', 'purchase', 'refund')
                  AND screening_starts_at >= toDateTime64({{start:String}}, 3, 'UTC')
                  AND screening_starts_at < toDateTime64({{end:String}}, 3, 'UTC')
                GROUP BY screening_id
                HAVING countIf(event_type = 'screening_cancelled') = 0 AND capacity > 0
            )
            GROUP BY key
            ORDER BY {"any(starts_at)" if by is OccupancyBy.SCREENING else "toInt64OrZero(key), key"}
            """,
            self._bounds(date_from, date_to),
        )
        hall_names: dict[str, str] = {}
        if by is OccupancyBy.HALL:
            found = await self.halls.find_by_ids({oid for oid in (_oid(r["key"]) for r in rows) if oid})
            hall_names = {str(k): h.name for k, h in found.items()}

        def label_of(row: dict[str, Any]) -> str:
            if by is OccupancyBy.WEEKDAY:
                return WEEKDAYS[int(row["key"]) - 1]
            if by is OccupancyBy.HOUR:
                return f"{int(row['key']):02d}:00"
            if by is OccupancyBy.HALL:
                return hall_names.get(row["key"], row["key"])
            return row["label"]

        return OccupancyReport(
            **self._range(date_from, date_to),
            by=by,
            rows=[
                OccupancyRow(
                    key=r["key"],
                    label=label_of(r),
                    screenings=r["screenings"],
                    seats=r["seats"],
                    sold=r["sold"],
                    occupancy_percent=_percent(r["sold"], r["seats"]),
                )
                for r in rows
            ],
        )

    # 3. Most popular movies and genres

    async def popular(self, date_from: date, date_to: date, limit: int) -> PopularReport:
        params = self._bounds(date_from, date_to) | {"limit": limit}
        movies = await self._rows(
            f"""
            SELECT movie_id, {NET_TICKETS} AS tickets, {NET_REVENUE} AS revenue
            FROM events
            WHERE event_type IN ('purchase', 'refund') AND {IN_TIME_RANGE}
            GROUP BY movie_id
            ORDER BY tickets DESC, movie_id
            LIMIT {{limit:UInt32}}
            """,
            params,
        )
        genres = await self._rows(
            f"""
            SELECT arrayJoin(genres) AS genre, {NET_TICKETS} AS tickets
            FROM events
            WHERE event_type IN ('purchase', 'refund') AND {IN_TIME_RANGE}
            GROUP BY genre
            ORDER BY tickets DESC, genre
            LIMIT {{limit:UInt32}}
            """,
            params,
        )
        titles = await self._titles({m["movie_id"] for m in movies})
        return PopularReport(
            **self._range(date_from, date_to),
            movies=[
                PopularMovie(movie_id=m["movie_id"], title=titles.get(m["movie_id"]), tickets=m["tickets"], revenue=m["revenue"])
                for m in movies
            ],
            genres=[PopularGenre(genre=g["genre"], tickets=g["tickets"]) for g in genres],
        )

    # 4. Conversion funnel: movie view -> seat hold -> purchase

    async def funnel(self, date_from: date, date_to: date, movie_id: str | None) -> FunnelReport:
        params = self._bounds(date_from, date_to) | {"movie": movie_id or ""}
        movie_filter = "AND ({movie:String} = '' OR movie_id = {movie:String})"
        [views] = await self._rows(
            f"SELECT count() AS n FROM events WHERE event_type = 'movie_view' AND {IN_TIME_RANGE} {movie_filter}",
            params,
        )
        # One row per user and screening they held seats of; "bought" if they also purchased.
        [holds] = await self._rows(
            f"""
            SELECT count() AS holds, countIf(bought) AS purchases
            FROM (
                SELECT user_id, screening_id, max(event_type = 'purchase') AS bought
                FROM events
                WHERE event_type IN ('seat_hold', 'purchase') AND {IN_TIME_RANGE} {movie_filter}
                GROUP BY user_id, screening_id
                HAVING max(event_type = 'seat_hold') = 1
            )
            """,
            params,
        )
        abandoned = holds["holds"] - holds["purchases"]
        return FunnelReport(
            **self._range(date_from, date_to),
            movie_id=movie_id,
            movie_views=views["n"],
            holds=holds["holds"],
            purchases=holds["purchases"],
            holds_without_purchase=abandoned,
            abandoned_percent=_percent(abandoned, holds["holds"]),
        )

    # 5. Average order total and the mix of seat types sold

    async def ticket_prices(self, date_from: date, date_to: date) -> TicketPriceReport:
        params = self._bounds(date_from, date_to)
        [totals] = await self._rows(
            f"""
            SELECT toInt64(count()) AS orders, toInt64(sum(tickets)) AS tickets, sum(amount) AS revenue
            FROM events WHERE event_type = 'purchase' AND {IN_TIME_RANGE}
            """,
            params,
        )
        mix = await self._rows(
            f"""
            SELECT arrayJoin(seat_types) AS seat_type, count() AS tickets
            FROM events WHERE event_type = 'purchase' AND {IN_TIME_RANGE}
            GROUP BY seat_type ORDER BY tickets DESC
            """,
            params,
        )
        # Each order is recorded as one purchase event, so this is the average order total.
        orders, tickets = totals["orders"], totals["tickets"]
        average = (Decimal(totals["revenue"]) / orders).quantize(Decimal("0.01")) if orders else None
        return TicketPriceReport(
            **self._range(date_from, date_to),
            orders=orders,
            tickets=tickets,
            average_order_total=average,
            seat_types=[
                SeatTypeShare(seat_type=m["seat_type"], tickets=m["tickets"], percent=_percent(m["tickets"], tickets))
                for m in mix
            ],
        )

    # 6. Audience by age group and genre

    async def audience(self, date_from: date, date_to: date) -> AudienceReport:
        rows = await self._rows(
            f"""
            SELECT
                multiIf(age < 18, 'under 18', age < 25, '18-24', age < 35, '25-34',
                        age < 45, '35-44', age < 55, '45-54', '55+') AS age_group,
                arrayJoin(genres) AS genre,
                toInt64(sum(tickets)) AS tickets
            FROM (
                SELECT toYear(event_time) - user_birth_year AS age, genres, tickets
                FROM events
                WHERE event_type = 'purchase' AND user_birth_year > 0 AND {IN_TIME_RANGE}
            )
            GROUP BY age_group, genre
            ORDER BY age_group, tickets DESC
            """,
            self._bounds(date_from, date_to),
        )
        return AudienceReport(**self._range(date_from, date_to), rows=[AudienceRow(**r) for r in rows])

    # 7. New registrations by period

    async def registrations(self, date_from: date, date_to: date, period: Period) -> RegistrationReport:
        rows = await self._rows(
            f"""
            SELECT {self._period_sql(period)} AS period, count() AS registrations
            FROM events
            WHERE event_type = 'registration' AND {IN_TIME_RANGE}
            GROUP BY period ORDER BY period
            """,
            self._bounds(date_from, date_to),
        )
        return RegistrationReport(
            **self._range(date_from, date_to), period=period, rows=[RegistrationRow(**r) for r in rows]
        )
