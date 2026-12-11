"""Fill an empty database with demo data (plan step 10).

    docker compose exec backend python -m scripts.seed          # refuses if there is data already
    docker compose exec backend python -m scripts.seed --reset  # deletes everything first

Creates 3 cinemas with 8 halls, 30 well-known movies that all open today, a week of screenings
(today and the next 6 days), a few hundred customers, orders with tickets, promo codes, and the
matching analytics events in ClickHouse. With --days-back N the movies open N days earlier and
the past screenings get sold tickets and reviews, so the reports have history.

Sales are kept small (--sales 0.01: 1 % of a realistic cinema's, a few hundred euros a week), so a
ticket bought during the demo visibly moves the reports. --sales 1 gives the full volume.

Documents are built with the domain classes and saved through the repositories' ``to_document``,
so they pass the same MongoDB validators as the API's own writes. The data is random but the
same on every run (fixed seed).

Demo accounts (password ``demo12345``): customer@example.com and staff@example.com.
The development admin is created as on API startup, if DEV_ADMIN_EMAIL is set.
"""

import argparse
import asyncio
import bisect
import math
import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import clickhouse_connect
from elasticsearch import AsyncElasticsearch
from argon2 import PasswordHasher
from bson import ObjectId
from pymongo import AsyncMongoClient
from redis.asyncio import Redis

from app.config import settings
from app.db.collections import ALL_COLLECTIONS
from app.db.init_db import init_mongo
from app.domain.catalog import AgeRating, CastMember, Cinema, Format, Hall, Movie, OpeningHours, Row, Seat, SeatType
from app.domain.event import Event, EventType
from app.domain.order import REFUND_DEADLINE, Order, OrderStatus, PromoCode, apply_discount, new_ticket_code, to_millis
from app.domain.review import Review
from app.domain.screening import Screening
from app.domain.user import Role, User
from app.repositories.cinema_repository import CinemaRepository
from app.repositories.event_store import EventStore, init_clickhouse
from app.repositories.hall_repository import HallRepository
from app.repositories.movie_repository import MovieRepository
from app.repositories.movie_search import MovieSearchIndex
from app.repositories.movie_search import client_options as search_options
from app.repositories.order_repository import OrderRepository
from app.repositories.promo_code_repository import PromoCodeRepository
from app.repositories.review_repository import ReviewRepository
from app.repositories.screening_repository import ScreeningRepository
from app.repositories.session_store import SessionStore
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthService

TZ = ZoneInfo(settings.timezone)
DEMO_PASSWORD = "demo12345"
rng = random.Random(42)

CINEMAS = [
    ("Aurora Cinema", "Vilnius", "Gedimino pr. 9", ["Hall 1", "Hall 2", "IMAX"]),
    ("Nemunas Cinema", "Kaunas", "Laisvės al. 50", ["Hall 1", "Hall 2", "Hall 3"]),
    ("Baltic Cinema", "Klaipėda", "Taikos pr. 61", ["Hall 1", "Hall 2"]),
]


@dataclass(frozen=True)
class Film:
    """A well-known film the demo cinemas screen as a re-release."""

    title: str
    year: int
    genres: list[str]
    duration_min: int
    age_rating: str
    languages: list[str]
    directors: list[str]
    cast: list[tuple[str, str]]  # (actor, character)
    plot: str


# All of them open on the first day of the schedule.
FILMS = [
    Film("The Godfather", 1972, ["crime", "drama"], 175, "N-16", ["en"], ["Francis Ford Coppola"],
         [("Marlon Brando", "Vito Corleone"), ("Al Pacino", "Michael Corleone"), ("James Caan", "Sonny Corleone")],
         "The ageing head of a New York crime family hands his empire to his reluctant youngest son."),
    Film("WALL-E", 2008, ["animation", "sci-fi", "family"], 98, "V", ["en"], ["Andrew Stanton"],
         [("Ben Burtt", "WALL-E"), ("Elissa Knight", "EVE"), ("Jeff Garlin", "Captain McCrea")],
         "A lonely trash-compacting robot left on an abandoned Earth follows a sleek probe into space."),
    Film("Howl's Moving Castle", 2004, ["animation", "fantasy", "romance"], 119, "V", ["ja", "en"], ["Hayao Miyazaki"],
         [("Chieko Baishō", "Sophie"), ("Takuya Kimura", "Howl"), ("Akihiro Miwa", "Witch of the Waste")],
         "A young hatter cursed into an old woman finds shelter in the walking castle of a vain wizard."),
    Film("Spirited Away", 2001, ["animation", "fantasy", "family"], 125, "V", ["ja", "en"], ["Hayao Miyazaki"],
         [("Rumi Hiiragi", "Chihiro"), ("Miyu Irino", "Haku"), ("Mari Natsuki", "Yubaba")],
         "A girl must work in a bathhouse for spirits to free her parents, who were turned into pigs."),
    Film("The Shawshank Redemption", 1994, ["drama"], 142, "N-16", ["en"], ["Frank Darabont"],
         [("Tim Robbins", "Andy Dufresne"), ("Morgan Freeman", "Red"), ("Bob Gunton", "Warden Norton")],
         "A banker serving a life sentence for murder forms a lasting friendship and quietly plans his way out."),
    Film("Pulp Fiction", 1994, ["crime", "thriller"], 154, "N-18", ["en"], ["Quentin Tarantino"],
         [("John Travolta", "Vincent Vega"), ("Samuel L. Jackson", "Jules Winnfield"), ("Uma Thurman", "Mia Wallace")],
         "Hitmen, a boxer and a pair of diner robbers cross paths in a story told out of order."),
    Film("The Dark Knight", 2008, ["action", "crime", "drama"], 152, "N-13", ["en"], ["Christopher Nolan"],
         [("Christian Bale", "Bruce Wayne"), ("Heath Ledger", "Joker"), ("Aaron Eckhart", "Harvey Dent")],
         "Batman and Gotham's new district attorney face a criminal who wants to watch the city burn."),
    Film("Inception", 2010, ["sci-fi", "action", "thriller"], 148, "N-13", ["en"], ["Christopher Nolan"],
         [("Leonardo DiCaprio", "Cobb"), ("Joseph Gordon-Levitt", "Arthur"), ("Elliot Page", "Ariadne")],
         "A thief who steals secrets from dreams is hired to plant an idea instead."),
    Film("Interstellar", 2014, ["sci-fi", "drama", "adventure"], 169, "N-13", ["en"], ["Christopher Nolan"],
         [("Matthew McConaughey", "Cooper"), ("Anne Hathaway", "Brand"), ("Jessica Chastain", "Murph")],
         "With crops failing on Earth, a former pilot leads a mission through a wormhole to find a new home."),
    Film("The Matrix", 1999, ["sci-fi", "action"], 136, "N-16", ["en"], ["Lana Wachowski", "Lilly Wachowski"],
         [("Keanu Reeves", "Neo"), ("Laurence Fishburne", "Morpheus"), ("Carrie-Anne Moss", "Trinity")],
         "A hacker learns that the world he knows is a simulation and joins the rebellion against its machines."),
    Film("Forrest Gump", 1994, ["drama", "romance", "comedy"], 142, "N-13", ["en"], ["Robert Zemeckis"],
         [("Tom Hanks", "Forrest Gump"), ("Robin Wright", "Jenny Curran"), ("Gary Sinise", "Lieutenant Dan")],
         "A kind-hearted man from Alabama drifts through decades of American history, never forgetting his first love."),
    Film("Toy Story", 1995, ["animation", "comedy", "family"], 81, "V", ["en"], ["John Lasseter"],
         [("Tom Hanks", "Woody"), ("Tim Allen", "Buzz Lightyear"), ("Don Rickles", "Mr. Potato Head")],
         "A cowboy doll's place as a boy's favourite toy is threatened by a flashy space ranger."),
    Film("The Lion King", 1994, ["animation", "family", "drama"], 88, "V", ["en"], ["Roger Allers", "Rob Minkoff"],
         [("Matthew Broderick", "Simba"), ("Jeremy Irons", "Scar"), ("James Earl Jones", "Mufasa")],
         "A lion cub flees his kingdom after his father's death and must return to claim his place."),
    Film("Back to the Future", 1985, ["sci-fi", "comedy", "adventure"], 116, "N-7", ["en"], ["Robert Zemeckis"],
         [("Michael J. Fox", "Marty McFly"), ("Christopher Lloyd", "Doc Brown"), ("Lea Thompson", "Lorraine Baines")],
         "A teenager sent thirty years into the past in a time-travelling car has to make sure his parents meet."),
    Film("Jurassic Park", 1993, ["sci-fi", "adventure", "thriller"], 127, "N-13", ["en"], ["Steven Spielberg"],
         [("Sam Neill", "Alan Grant"), ("Laura Dern", "Ellie Sattler"), ("Jeff Goldblum", "Ian Malcolm")],
         "Scientists touring an island theme park of cloned dinosaurs are stranded when the power fails."),
    Film("Titanic", 1997, ["romance", "drama"], 194, "N-13", ["en"], ["James Cameron"],
         [("Leonardo DiCaprio", "Jack Dawson"), ("Kate Winslet", "Rose DeWitt Bukater"), ("Billy Zane", "Cal Hockley")],
         "A penniless artist and an engaged young aristocrat fall in love aboard the doomed ocean liner."),
    Film("The Lord of the Rings: The Fellowship of the Ring", 2001, ["fantasy", "adventure"], 178, "N-13", ["en"],
         ["Peter Jackson"],
         [("Elijah Wood", "Frodo Baggins"), ("Ian McKellen", "Gandalf"), ("Viggo Mortensen", "Aragorn")],
         "A hobbit sets out with eight companions to destroy a ring that would give its maker power over Middle-earth."),
    Film("Star Wars", 1977, ["sci-fi", "adventure", "action"], 121, "N-7", ["en"], ["George Lucas"],
         [("Mark Hamill", "Luke Skywalker"), ("Harrison Ford", "Han Solo"), ("Carrie Fisher", "Princess Leia")],
         "A farm boy, a smuggler and two droids set out to rescue a princess from the Empire's battle station."),
    Film("Alien", 1979, ["horror", "sci-fi"], 117, "N-16", ["en"], ["Ridley Scott"],
         [("Sigourney Weaver", "Ripley"), ("Tom Skerritt", "Dallas"), ("John Hurt", "Kane")],
         "The crew of a space freighter answer a distress call and bring a deadly creature on board."),
    Film("The Shining", 1980, ["horror", "thriller"], 146, "N-18", ["en"], ["Stanley Kubrick"],
         [("Jack Nicholson", "Jack Torrance"), ("Shelley Duvall", "Wendy Torrance"), ("Danny Lloyd", "Danny Torrance")],
         "A writer taking a winter job as caretaker of an isolated hotel slowly turns on his family."),
    Film("Parasite", 2019, ["thriller", "drama", "comedy"], 132, "N-16", ["ko"], ["Bong Joon-ho"],
         [("Song Kang-ho", "Kim Ki-taek"), ("Choi Woo-shik", "Kim Ki-woo"), ("Park So-dam", "Kim Ki-jung")],
         "A poor family talks its way, one member at a time, into jobs in a wealthy household."),
    Film("Amélie", 2001, ["romance", "comedy"], 122, "N-13", ["fr"], ["Jean-Pierre Jeunet"],
         [("Audrey Tautou", "Amélie Poulain"), ("Mathieu Kassovitz", "Nino Quincampoix"), ("Rufus", "Raphaël Poulain")],
         "A shy Parisian waitress secretly arranges small happinesses for the people around her."),
    Film("Gladiator", 2000, ["action", "drama", "adventure"], 155, "N-16", ["en"], ["Ridley Scott"],
         [("Russell Crowe", "Maximus"), ("Joaquin Phoenix", "Commodus"), ("Connie Nielsen", "Lucilla")],
         "A betrayed Roman general, sold into slavery, fights his way through the arena towards the emperor."),
    Film("Up", 2009, ["animation", "adventure", "comedy"], 96, "V", ["en"], ["Pete Docter"],
         [("Ed Asner", "Carl Fredricksen"), ("Jordan Nagai", "Russell"), ("Christopher Plummer", "Charles Muntz")],
         "An old widower ties thousands of balloons to his house and flies to South America, with a stowaway scout."),
    Film("Finding Nemo", 2003, ["animation", "family", "comedy"], 100, "V", ["en"], ["Andrew Stanton"],
         [("Albert Brooks", "Marlin"), ("Ellen DeGeneres", "Dory"), ("Alexander Gould", "Nemo")],
         "An anxious clownfish crosses the ocean with a forgetful friend to find his captured son."),
    Film("My Neighbor Totoro", 1988, ["animation", "fantasy", "family"], 86, "V", ["ja", "en"], ["Hayao Miyazaki"],
         [("Noriko Hidaka", "Satsuki"), ("Chika Sakamoto", "Mei"), ("Hitoshi Takagi", "Totoro")],
         "Two sisters who move to the countryside befriend the gentle forest spirits living nearby."),
    Film("Princess Mononoke", 1997, ["animation", "fantasy", "adventure"], 134, "N-13", ["ja", "en"],
         ["Hayao Miyazaki"],
         [("Yōji Matsuda", "Ashitaka"), ("Yuriko Ishida", "San"), ("Yūko Tanaka", "Lady Eboshi")],
         "A cursed prince is caught in a war between the gods of the forest and an iron-making town."),
    Film("Fight Club", 1999, ["drama", "thriller"], 139, "N-18", ["en"], ["David Fincher"],
         [("Edward Norton", "The Narrator"), ("Brad Pitt", "Tyler Durden"), ("Helena Bonham Carter", "Marla Singer")],
         "An insomniac office worker and a soap salesman start an underground fighting club that grows out of control."),
    Film("Schindler's List", 1993, ["drama", "war"], 195, "N-16", ["en"], ["Steven Spielberg"],
         [("Liam Neeson", "Oskar Schindler"), ("Ben Kingsley", "Itzhak Stern"), ("Ralph Fiennes", "Amon Göth")],
         "A German industrialist saves more than a thousand Jewish workers during the Holocaust."),
    Film("Casablanca", 1942, ["romance", "drama", "war"], 102, "N-7", ["en"], ["Michael Curtiz"],
         [("Humphrey Bogart", "Rick Blaine"), ("Ingrid Bergman", "Ilsa Lund"), ("Paul Henreid", "Victor Laszlo")],
         "A cynical nightclub owner in wartime Morocco meets the woman who left him, now married to a resistance leader."),
]
FIRST = ["Jonas", "Ona", "Lukas", "Ieva", "Matas", "Austėja", "Paulius", "Gabija", "Tomas", "Emilija", "Karolis",
         "Urtė", "Domas", "Kamilė", "Mantas", "Rūta", "Andrius", "Greta", "Darius", "Simona"]
LAST = ["Kazlauskas", "Petrauskas", "Jankauskas", "Stankevičius", "Vasiliauskas", "Žukauskas", "Butkus", "Paulauskas",
        "Urbonas", "Kavaliauskas", "Navickas", "Ramanauskas", "Savickas", "Rutkauskas", "Baranauskas"]
REVIEW_TEXT = {
    (1, 4): ["Not for me.", "Too long and too slow.", "I expected more."],
    (5, 7): ["Decent, worth a look.", "Good cast, weak ending.", "Fine for a Friday evening."],
    (8, 10): ["Loved it!", "One of the best this year.", "Beautiful on the big screen.", "Would watch again."],
}


@dataclass
class Plan:
    """Everything the seed creates, kept in memory and written in bulk at the end."""

    cinemas: list[Cinema] = field(default_factory=list)
    halls: list[Hall] = field(default_factory=list)
    movies: list[Movie] = field(default_factory=list)
    screenings: list[Screening] = field(default_factory=list)
    users: list[User] = field(default_factory=list)
    orders: list[Order] = field(default_factory=list)
    reviews: list[Review] = field(default_factory=list)
    promo_codes: list[PromoCode] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    popularity: dict[ObjectId, float] = field(default_factory=dict)  # movie id -> 0..1
    sales: float = 1.0  # share of a realistic cinema's ticket sales to create
    quality: dict[ObjectId, float] = field(default_factory=dict)  # movie id -> average rating it tends to get


def local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=TZ).astimezone(UTC)


def random_between(start: datetime, end: datetime) -> datetime:
    if end <= start:
        return start
    return start + timedelta(seconds=rng.uniform(0, (end - start).total_seconds()))


def make_layout(rows: int, seats_per_row: int) -> list[Row]:
    """Rows A, B, ...: wheelchair places at the ends of row A, VIP seats in the back row."""
    layout = []
    for r in range(rows):
        name = chr(ord("A") + r)
        seats = []
        for n in range(1, seats_per_row + 1):
            if r == 0 and n in (1, seats_per_row):
                kind = SeatType.WHEELCHAIR
            elif r == rows - 1:
                kind = SeatType.VIP
            else:
                kind = SeatType.STANDARD
            seats.append(Seat(number=n, type=kind))
        layout.append(Row(row=name, seats=seats))
    return layout


def prices_for(fmt: Format, starts_at: datetime) -> dict[SeatType, Decimal]:
    extra = {Format.TWO_D: Decimal("0"), Format.THREE_D: Decimal("2"), Format.IMAX: Decimal("4")}[fmt]
    if starts_at.astimezone(TZ).hour >= 18:
        extra += Decimal("1")
    return {
        SeatType.STANDARD: Decimal("7.50") + extra,
        SeatType.VIP: Decimal("11.00") + extra,
        SeatType.WHEELCHAIR: Decimal("5.50") + extra,
    }


def build_catalogue(plan: Plan, first_day: date) -> None:
    for name, city, address, hall_names in CINEMAS:
        cinema = Cinema(
            id=ObjectId(), name=name, city=city, address=address, opening_hours=OpeningHours(open="10:00", close="01:00")
        )
        plan.cinemas.append(cinema)
        for hall_name in hall_names:
            if hall_name == "IMAX":
                formats, rows, per_row = [Format.TWO_D, Format.THREE_D, Format.IMAX], 12, 18
            else:
                formats, rows, per_row = [Format.TWO_D, Format.THREE_D], rng.randint(7, 10), rng.randint(10, 14)
            plan.halls.append(
                Hall(id=ObjectId(), cinema_id=cinema.id, name=hall_name, formats=formats, layout=make_layout(rows, per_row))
            )

    for film in FILMS:
        # release_date is when the cinemas start screening it; the original year is in the description.
        movie = Movie(
            id=ObjectId(),
            title=film.title,
            description=f"{film.plot} ({film.year})",
            genres=film.genres,
            duration_min=film.duration_min,
            age_rating=AgeRating(film.age_rating),
            release_date=first_day,
            languages=film.languages,
            cast=[CastMember(name=name, character=character) for name, character in film.cast],
            directors=film.directors,
        )
        plan.movies.append(movie)
        plan.popularity[movie.id] = rng.betavariate(2, 3)
        plan.quality[movie.id] = rng.uniform(4.5, 9.0)


def build_screenings(plan: Plan, first_day: date, last_day: date) -> None:
    """Each hall plays films back to back from 10:00 until the last start at about 22:30.

    Every film gets a screening before any film gets a second one; after that, popular films are picked more often.
    """
    not_yet_shown = list(plan.movies)
    day = first_day
    while day <= last_day:
        showing = [m for m in plan.movies if m.release_date <= day]
        for hall in plan.halls:
            cursor = local(day, 10)
            last_start = local(day, 22, 30)
            while True:
                minutes = math.ceil(cursor.minute / 15) * 15
                start = cursor.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=minutes)
                if start > last_start:
                    break
                waiting = [m for m in not_yet_shown if m.release_date <= day]
                if waiting:
                    movie = waiting[0]
                    not_yet_shown.remove(movie)
                else:
                    weights = [plan.popularity[m.id] + 0.05 for m in showing]
                    movie = rng.choices(showing, weights)[0]
                fmt = rng.choice(hall.formats)
                screening = Screening.plan(
                    movie=movie,
                    hall=hall,
                    starts_at=start,
                    format=fmt,
                    language=movie.languages[0],
                    subtitles="lt",
                    prices=prices_for(fmt, start),
                    now=start - timedelta(days=30),  # the domain only allows future starts
                )
                plan.screenings.append(screening)
                hall.screenings_added += 1
                # The next film can start once the last occupied slot is over.
                cursor = screening.slots[-1] + timedelta(minutes=15 * (1 + rng.choice([0, 0, 1, 2])))
        day += timedelta(days=1)


def build_users(plan: Plan, password_hash: str, start: datetime, now: datetime, count: int) -> None:
    for n in range(count):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        created = random_between(start - timedelta(days=60), now) if n >= 40 else start - timedelta(days=rng.randint(61, 400))
        plan.users.append(
            User(
                id=ObjectId(),
                name=first,
                surname=last,
                birth_year=int(min(2010, max(1950, rng.gauss(1993, 13)))),
                email=f"{first.lower().translate(str.maketrans('ąčęėįšųūž', 'aceeisuuz'))}.{n}@example.com",
                password_hash=password_hash,
                role=Role.CUSTOMER,
                created_at=to_millis(created),
                watchlist=[m.id for m in rng.sample(plan.movies, rng.randint(0, 4))],
            )
        )
    plan.users.sort(key=lambda u: u.created_at)


def demand(plan: Plan, screening: Screening) -> float:
    """Share of seats a screening sells: popular films, evenings and weekends sell more."""
    local_start = screening.starts_at.astimezone(TZ)
    hour = local_start.hour
    time_factor = 0.45 if hour < 14 else 0.7 if hour < 18 else 1.0
    weekend = 1.3 if local_start.weekday() >= 4 else 1.0
    base = 0.08 + 0.75 * plan.popularity[screening.movie_id]
    return min(0.95, base * time_factor * weekend * rng.uniform(0.7, 1.2))


def build_orders(plan: Plan, now: datetime, promo: PromoCode) -> None:
    halls = {h.id: h for h in plan.halls}
    movies = {m.id: m for m in plan.movies}
    user_times = [u.created_at for u in plan.users]

    def screening_fields(s: Screening) -> dict:
        return {
            "movie_id": str(s.movie_id),
            "genres": movies[s.movie_id].genres,
            "cinema_id": str(s.cinema_id),
            "hall_id": str(s.hall_id),
            "hall_capacity": halls[s.hall_id].seat_count,
            "screening_id": str(s.id),
            "screening_starts_at": s.starts_at,
        }

    for s in plan.screenings:
        hall = halls[s.hall_id]
        fields = screening_fields(s)
        plan.events.append(Event(type=EventType.SCREENING_SCHEDULED, time=s.starts_at - timedelta(days=14), **fields))
        # Upcoming screenings have sold only part of what they will.
        sold_share = demand(plan, s) * plan.sales
        if s.starts_at > now:
            days_left = (s.starts_at - now).total_seconds() / 86400
            sold_share *= max(0.05, 1 - days_left / 10)
        free = list(hall.seats().items())
        rng.shuffle(free)
        to_sell = int(len(free) * sold_share + rng.random())  # rounded at random, so small shares still sell some
        sale_window_start = max(s.starts_at - timedelta(days=10), now - timedelta(days=200))
        sale_window_end = min(s.starts_at - timedelta(minutes=10), now)
        while to_sell > 0 and free:
            size = min(to_sell, rng.choice([1, 2, 2, 2, 3, 4]), 8)
            seats = dict(free[:size])
            del free[:size]
            to_sell -= size
            bought_at = random_between(sale_window_start, sale_window_end)
            buyers = plan.users[: max(1, bisect.bisect_right(user_times, bought_at))]  # registered by then
            user = rng.choice(buyers[-200:] if rng.random() < 0.5 else buyers)
            use_promo = rng.random() < 0.06
            order = Order.buy(user_id=user.id, screening=s, seats=seats, promo=promo if use_promo else None, now=bought_at)
            if use_promo:
                promo.used += 1
            plan.orders.append(order)
            add_order_events(plan, order, user, fields, bought_at)

            refund_deadline = s.starts_at - REFUND_DEADLINE
            if rng.random() < 0.07 and bought_at < refund_deadline:
                refunded_at = random_between(bought_at, min(refund_deadline, now))
                if refunded_at < now:
                    order.status = OrderStatus.REFUNDED
                    order.refunded_at = to_millis(refunded_at)
                    plan.events.append(order_event(EventType.REFUND, order, user, fields, refunded_at))
                    continue
            if s.starts_at < now:
                for ticket in order.tickets:
                    if rng.random() < 0.88:
                        ticket.scanned_at = to_millis(s.starts_at - timedelta(minutes=rng.randint(1, 25)))
                        plan.events.append(
                            Event(type=EventType.TICKET_SCAN, time=ticket.scanned_at, user_id=str(user.id),
                                  order_id=str(order.id), tickets=1, **fields)
                        )


def order_event(event_type: EventType, order: Order, user: User, fields: dict, when: datetime) -> Event:
    return Event(
        type=event_type,
        time=when,
        user_id=str(user.id),
        user_birth_year=user.birth_year if event_type is EventType.PURCHASE else 0,
        order_id=str(order.id),
        tickets=len(order.tickets),
        seat_types=[t.seat_type.value for t in order.tickets],
        amount=order.total,
        **fields,
    )


def add_order_events(plan: Plan, order: Order, user: User, fields: dict, bought_at: datetime) -> None:
    """The path to a purchase: a login, movie page views, a hold, the purchase; some holds are abandoned."""
    plan.events.append(Event(type=EventType.LOGIN, time=bought_at - timedelta(minutes=12), user_id=str(user.id),
                             user_birth_year=user.birth_year))
    for _ in range(rng.choice([1, 1, 2, 3])):
        plan.events.append(
            Event(type=EventType.MOVIE_VIEW, time=bought_at - timedelta(minutes=rng.randint(5, 600)), user_id=str(user.id),
                  user_birth_year=user.birth_year, movie_id=fields["movie_id"], genres=fields["genres"])
        )
    hold_time = bought_at - timedelta(minutes=rng.randint(1, 8))
    for ticket in order.tickets:
        plan.events.append(Event(type=EventType.SEAT_HOLD, time=hold_time, user_id=str(user.id),
                                 tickets=1, seat_types=[ticket.seat_type.value], **fields))
    plan.events.append(order_event(EventType.PURCHASE, order, user, fields, bought_at))
    # Someone else looked at the same film and held a seat but never bought.
    if rng.random() < 0.3:
        other = rng.choice(plan.users)
        plan.events.append(Event(type=EventType.MOVIE_VIEW, time=bought_at, movie_id=fields["movie_id"], genres=fields["genres"]))
        plan.events.append(Event(type=EventType.SEAT_HOLD, time=bought_at, user_id=str(other.id), tickets=1,
                                 seat_types=["standard"], **fields))


def build_reviews(plan: Plan, now: datetime) -> None:
    """About a fifth of users who were let in to a film review it, once per film, before `now`."""
    screenings = {s.id: s for s in plan.screenings}
    reviewed: set[tuple[ObjectId, ObjectId]] = set()
    for order in plan.orders:
        scanned = [t.scanned_at for t in order.tickets if t.scanned_at]
        screening = screenings[order.screening_id]
        movie_id = screening.movie_id
        if not scanned or screening.ends_at > now or (order.user_id, movie_id) in reviewed or rng.random() > 0.2:
            continue
        # Written up to two days after the film, and never after the seed runs.
        written = min(screening.ends_at + timedelta(hours=rng.randint(1, 48)), now)
        reviewed.add((order.user_id, movie_id))
        rating = max(1, min(10, round(rng.gauss(plan.quality[movie_id], 1.6))))
        texts = next(t for (low, high), t in REVIEW_TEXT.items() if low <= rating <= high)
        plan.reviews.append(
            Review(id=ObjectId(), user_id=order.user_id, movie_id=movie_id, rating=rating, text=rng.choice(texts),
                   created_at=to_millis(written))
        )


def add_demo_accounts(plan: Plan, password_hash: str, now: datetime) -> list[User]:
    long_ago = to_millis(now - timedelta(days=200))
    customer = User(id=ObjectId(), name="Demo", surname="Customer", birth_year=1998, email="customer@example.com",
                    password_hash=password_hash, role=Role.CUSTOMER, created_at=long_ago,
                    watchlist=[m.id for m in plan.movies[:3]])
    staff = User(id=ObjectId(), name="Demo", surname="Staff", birth_year=1990, email="staff@example.com",
                 password_hash=password_hash, role=Role.STAFF, created_at=long_ago)
    plan.users += [customer, staff]
    plan.users.sort(key=lambda u: u.created_at)
    return [customer, staff]


def give_demo_customer_tickets(plan: Plan, customer: User, now: datetime) -> None:
    """A past visit with a scanned ticket (so the demo can leave a review) and an upcoming order."""
    halls = {h.id: h for h in plan.halls}
    sold = {(o.screening_id, seat) for o in plan.orders if o.status is OrderStatus.PAID for seat in o.seats}
    reviewed = {r.movie_id for r in plan.reviews if r.user_id == customer.id}
    past = next(
        (s for s in reversed(plan.screenings) if s.ends_at < now - timedelta(days=1) and s.movie_id not in reviewed),
        None,
    )
    # Upcoming and still refundable; ideally a couple of days ahead, else the latest there is.
    upcoming = sorted(
        (s for s in plan.screenings if s.starts_at > now + REFUND_DEADLINE + timedelta(hours=1)), key=lambda s: s.starts_at
    )
    future = next((s for s in upcoming if s.starts_at > now + timedelta(days=2)), upcoming[-1] if upcoming else None)
    for screening, scanned in ((past, True), (future, False)):
        if screening is None:  # e.g. --days-back 0 or --days-ahead 0
            continue
        free = [
            (seat, kind)
            for seat, kind in halls[screening.hall_id].seats().items()
            if (screening.id, seat) not in sold and kind is SeatType.STANDARD
        ]
        order = Order.buy(user_id=customer.id, screening=screening, seats=dict(free[:2]), promo=None,
                          now=min(now, screening.starts_at) - timedelta(days=1))
        if scanned:
            for ticket in order.tickets:
                ticket.scanned_at = to_millis(screening.starts_at - timedelta(minutes=5))
        plan.orders.append(order)


async def write(plan: Plan, db, events: EventStore) -> None:
    repos = {
        "cinemas": (CinemaRepository(db), plan.cinemas),
        "halls": (HallRepository(db), plan.halls),
        "movies": (MovieRepository(db), plan.movies),
        "screenings": (ScreeningRepository(db), plan.screenings),
        "users": (UserRepository(db), plan.users),
        "orders": (OrderRepository(db), plan.orders),
        "reviews": (ReviewRepository(db), plan.reviews),
        "promo_codes": (PromoCodeRepository(db), plan.promo_codes),
    }
    for name, (repo, items) in repos.items():
        docs = [repo.to_document(item) for item in items]
        if name == "halls":
            for doc, hall in zip(docs, plan.halls, strict=True):
                doc["screenings_added"] = hall.screenings_added
        for start in range(0, len(docs), 5000):
            await repo.collection.insert_many(docs[start : start + 5000], ordered=False)
        print(f"  {name}: {len(docs)}")
    plan.events.sort(key=lambda e: e.time)
    for start in range(0, len(plan.events), 50_000):
        await events.add_many(plan.events[start : start + 50_000])
    print(f"  events: {len(plan.events)}")


async def rebuild_search_index(db) -> None:
    """Index the new movies (and drop the old ones). Search is optional, so a failure only warns."""
    es = AsyncElasticsearch(**search_options(settings))
    try:
        count = await MovieSearchIndex(es, settings.elasticsearch_index, MovieRepository(db)).rebuild()
        print(f"  search index: {count}")
    except Exception as exc:
        print(f"  search index: skipped, Elasticsearch isn't reachable ({type(exc).__name__}); "
              "run python -m scripts.reindex once it's up")
    finally:
        await es.close()


async def main(reset: bool, users: int, days_back: int, days_ahead: int, sales: float = 0.01) -> None:
    mongo = AsyncMongoClient(settings.mongo_url, tz_aware=True)
    db = mongo[settings.mongo_db]
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    await init_mongo(db)
    await init_clickhouse(settings)
    clickhouse = await clickhouse_connect.get_async_client(
        host=settings.clickhouse_host, port=settings.clickhouse_port, username=settings.clickhouse_user,
        password=settings.clickhouse_password, database=settings.clickhouse_db,
    )
    events = EventStore(clickhouse)
    try:
        if reset:
            for spec in ALL_COLLECTIONS:
                await db[spec.name].delete_many({})
            await events.truncate()
            await redis.flushdb()  # sessions, seat holds and cached responses
            print("Deleted all data in MongoDB, ClickHouse events and Redis")
        elif await db.movies.find_one() is not None:
            raise SystemExit("The database already has data. Run with --reset to delete it and seed again.")

        now = datetime.now(UTC)
        today = now.astimezone(TZ).date()
        first_day, last_day = today - timedelta(days=days_back), today + timedelta(days=days_ahead)
        password_hash = PasswordHasher().hash(DEMO_PASSWORD)

        plan = Plan(sales=sales)
        print("Building demo data...")
        build_catalogue(plan, first_day)
        build_screenings(plan, first_day, last_day)
        build_users(plan, password_hash, local(first_day, 0), now, users)
        for user in plan.users:
            plan.events.append(Event(type=EventType.REGISTRATION, time=user.created_at, user_id=str(user.id),
                                     user_birth_year=user.birth_year))
        welcome = PromoCode(id=ObjectId(), code="WELCOME10", discount_percent=10, valid_from=to_millis(now - timedelta(days=365)),
                            valid_to=to_millis(now + timedelta(days=365)), usage_limit=100_000)
        winter = PromoCode(id=ObjectId(), code="WINTER20", discount_percent=20, valid_from=to_millis(now - timedelta(days=1)),
                           valid_to=to_millis(now + timedelta(days=60)), usage_limit=50)
        plan.promo_codes += [welcome, winter]
        build_orders(plan, now, welcome)
        build_reviews(plan, now)
        # Added after the random orders, so the demo customer has only the two orders below.
        customer, _staff = add_demo_accounts(plan, password_hash, now)
        give_demo_customer_tickets(plan, customer, now)
        # Totals must match the tickets, the same as Order.buy would compute them.
        assert all(o.total == apply_discount(sum(t.price for t in o.tickets), o.discount_percent) for o in plan.orders)

        print("Writing...")
        await write(plan, db, events)
        await rebuild_search_index(db)

        if settings.dev_admin_email and settings.dev_admin_password:
            auth = AuthService(UserRepository(db), SessionStore(redis, settings.session_ttl_seconds))
            await auth.ensure_admin(settings.dev_admin_email, settings.dev_admin_password)
            print(f"Admin: {settings.dev_admin_email}")
        print(f"Demo accounts (password {DEMO_PASSWORD}): customer@example.com, staff@example.com")
        print(f"Promo codes: {welcome.code} ({welcome.discount_percent} %), {winter.code} ({winter.discount_percent} %)")
    finally:
        await clickhouse.close()
        await redis.aclose()
        await mongo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fill the database with demo data.")
    parser.add_argument("--reset", action="store_true", help="delete all existing data first")
    parser.add_argument("--users", type=int, default=300, help="how many customers (default 300)")
    parser.add_argument("--sales", type=float, default=0.01, help="share of a realistic cinema's ticket sales (default 0.01)")
    parser.add_argument("--days-back", type=int, default=0, help="days of past screenings and orders (default 0)")
    parser.add_argument("--days-ahead", type=int, default=6, help="days of screenings after today (default 6)")
    args = parser.parse_args()
    asyncio.run(main(args.reset, args.users, args.days_back, args.days_ahead, args.sales))
