# Architecture and data model

Diagrams for the presentation. GitHub draws the Mermaid blocks; for slides, paste a block into
[mermaid.live](https://mermaid.live) and export it as SVG or PNG.

## System

```mermaid
flowchart LR
    browser["Browser<br/>React + Vite"]
    staff["Staff at the entrance<br/>(same app, scan page)"]

    subgraph api["Backend: FastAPI"]
        direction TB
        routers["Routers<br/>HTTP, validation (Pydantic), OpenAPI"]
        services["Services<br/>business rules"]
        repos["Repositories<br/>one per collection or store"]
        recorder["Event recorder<br/>background tasks"]
        routers --> services --> repos
        services -. "after the response" .-> recorder
    end

    mongo[("MongoDB<br/>all domain data")]
    redis[("Redis<br/>sessions, seat holds,<br/>response cache")]
    clickhouse[("ClickHouse<br/>events, reports")]
    elastic[("Elasticsearch<br/>movie search index")]

    browser -- "/api (Vite proxy)" --> routers
    staff --> routers
    repos --> mongo
    repos --> redis
    repos -- "reports" --> clickhouse
    recorder -- "async insert" --> clickhouse
    repos -- "search, index on save" --> elastic
```

| Store | Holds | Why this store |
|---|---|---|
| MongoDB | users, cinemas, halls, movies, screenings, orders with tickets, promo codes, reviews | Documents match the entities: an order with its tickets, a hall with its seat layout. Unique indexes and single-document atomic updates stop every conflict without transactions (see [Conflicting data](requirements.md#conflicting-data)). |
| Redis | sessions, 10-minute seat holds, cached schedules, movie pages, ratings and reports | Data that expires by itself (`EX`), and `SET NX`, which lets exactly one user hold a seat. Losing Redis loses holds and cache, never a sale. |
| ClickHouse | one row per event: views, holds, purchases, refunds, scans, registrations, logins | Reports scan millions of rows by time and group by many columns. A wide table means no joins. |
| Elasticsearch | a copy of each movie's text: title, description, cast, directors, genres | Full-text search with typo tolerance and relevance ranking. It only finds ids; the movies are read from MongoDB, so it can be rebuilt at any time. |

**Startup.** The API creates every MongoDB collection with its validator and indexes before it serves
requests. Until then every route except `/health` answers 503. ClickHouse and Elasticsearch are set
up in the background: if one is down, everything except reports or search keeps working.

## Buying a ticket

```mermaid
sequenceDiagram
    actor C as Customer
    participant A as API
    participant R as Redis
    participant M as MongoDB
    participant CH as ClickHouse

    C->>A: POST /screenings/{id}/holds {seat: "E-7"}
    A->>R: SET hold:{screening}:E-7 user NX EX 600
    R-->>A: OK (or nil: someone else holds it → 409 seat_held)
    A-->>C: 201, held for 10 minutes

    C->>A: POST /orders {seats: ["E-7"], promo_code}
    A->>R: are these holds still mine?
    A->>M: promo_codes.updateOne({code, used < limit}, {$inc: {used: 1}})
    A->>M: orders.insertOne(order with its tickets)
    Note over M: unique index {screening_id, tickets.seat}<br/>(paid orders only): a seat sold twice → E11000 → 409 seats_taken
    A->>R: delete the holds
    A-->>C: 201, order with ticket codes (QR)
    A--)CH: purchase event (background)
```

If the order insert fails, the promo code use is given back with `$inc: {used: -1}`. If Redis lost
the holds in the meantime, the unique index still stops a double sale: the race test sends 50
parallel checkouts and inserts for one seat, and exactly one succeeds.

## Data model

### MongoDB

Each entity is one collection. What is always read with its parent is embedded in it.

```dbml
// Use DBML to define your database structure
// Docs: https://dbml.dbdiagram.io/docs

Table users {
  _id ObjectId [pk]
  name string
  surname string
  birth_year int
  email string [unique]
  password_hash string
  role string [note: 'customer, staff, admin']
  watchlist "ObjectId[]" [note: 'movie ids']
  created_at date
}

Table cinemas {
  _id ObjectId [pk]
  name string [note: 'unique per city']
  city string
  address string
  opening_hours object [note: 'open, close']
  version int

  indexes {
    (city, name) [unique]
  }
}

Table halls {
  _id ObjectId [pk]
  cinema_id ObjectId
  name string [note: 'unique per cinema']
  formats "string[]" [note: '2D, 3D, IMAX']
  layout "Row[]" [note: 'embedded']
  version int

  indexes {
    (cinema_id, name) [unique]
  }
}

Table Row {
  row string [note: 'A, B, ...']
  seats "Seat[]" [note: 'number, type']

  Note: 'Embedded in halls.layout, not a collection'
}

Table movies {
  _id ObjectId [pk]
  title string
  genres "string[]"
  duration_min int
  age_rating string
  release_date date
  languages "string[]"
  cast "CastMember[]" [note: 'embedded']
  directors "string[]"
  version int
}

Table screenings {
  _id ObjectId [pk]
  movie_id ObjectId
  hall_id ObjectId
  cinema_id ObjectId [note: 'copied from the hall']
  starts_at date
  ends_at date
  format string
  language string
  prices object [note: 'per seat type']
  status string [note: 'scheduled, cancelled']
  slots "date[]" [note: '15-minute slots, unique per hall']
  version int
}

Table orders {
  _id ObjectId [pk]
  user_id ObjectId
  screening_id ObjectId
  screening_starts_at date [note: 'copied, for the refund deadline']
  tickets "Ticket[]" [note: '1 to 8, embedded']
  promo_code string
  discount_percent int
  total decimal
  status string [note: 'paid, refunded']
  created_at date
}

Table Ticket {
  code string [unique, note: 'the QR code']
  seat string [note: 'unique per screening while paid']
  seat_type string
  price decimal
  scanned_at date

  Note: 'Embedded in orders.tickets, not a collection'
}

Table promo_codes {
  _id ObjectId [pk]
  code string [unique]
  discount_percent int
  valid_from date
  valid_to date
  usage_limit int
  used int
}

Table reviews {
  _id ObjectId [pk]
  user_id ObjectId
  movie_id ObjectId
  rating int [note: '1 to 10']
  text string
  created_at date

  indexes {
    (user_id, movie_id) [unique]
  }
}

Ref: halls.cinema_id > cinemas._id
Ref: Row.row > halls.layout // embedded
Ref: screenings.hall_id > halls._id
Ref: screenings.movie_id > movies._id
Ref: orders.screening_id > screenings._id
Ref: orders.user_id > users._id
Ref: Ticket.code > orders.tickets // embedded
Ref: reviews.user_id > users._id
Ref: reviews.movie_id > movies._id
Ref: users.watchlist <> movies._id
Ref: orders.promo_code > promo_codes.code
```

Indexes that enforce a rule (the others only speed up reads):

| Collection | Index | Rule |
|---|---|---|
| orders | `{screening_id, tickets.seat}` unique, partial on `status: "paid"` | a seat is sold once; a refund frees it |
| orders | `{tickets.code}` unique | every QR code is different |
| screenings | `{hall_id, slots}` unique, partial on `status: "scheduled"` | no two screenings in one hall overlap, counting cleaning |
| reviews | `{user_id, movie_id}` unique | one review per movie and user |
| users | `{email}` unique (emails stored in lower case) | one account per email |
| cinemas, halls, promo_codes | name or code unique | no duplicates |

Every collection also has a `$jsonSchema` validator (`backend/app/db/collections.py`), so even a bug or a
manual insert can't store a document with a missing field, a wrong type or an unknown status.

### Redis

| Key | Value | Expires | Used for |
|---|---|---|---|
| `session:{token}` | user id | 7 days | logged-in sessions (FR1) |
| `hold:{screening_id}:{seat}` | user id | 10 minutes | seat holds, `SET NX EX` (FR5) |
| `cache:{scope}:generation` | number | never | bumping it clears a whole scope at once |
| `cache:{scope}:{generation}:{name}` | JSON response | 5 minutes (reports: 60 s) | schedule, movie page, rating, reports (FR4, FR9, FR12) |

Scopes are `catalog` (schedules and movie pages, cleared by any catalogue or screening change),
`rating:{movie_id}` (cleared by a new review) and `reports` (never cleared, only expires after 60 seconds).

### ClickHouse

One wide table, so reports never join:

| Column | Type | |
|---|---|---|
| `event_time` | `DateTime64(3, 'UTC')` | |
| `event_type` | `LowCardinality(String)` | registration, login, movie_view, schedule_view, seat_hold, purchase, refund, ticket_scan, screening_scheduled, screening_cancelled |
| `user_id`, `user_birth_year` | `String`, `UInt16` | audience by age group |
| `movie_id`, `genres` | `String`, `Array(LowCardinality(String))` | popular movies and genres |
| `cinema_id`, `hall_id`, `hall_capacity` | `String`, `String`, `UInt16` | occupancy |
| `screening_id`, `screening_starts_at` | `String`, `DateTime64` | occupancy by weekday and hour |
| `order_id`, `tickets`, `seat_types`, `amount` | `String`, `UInt8`, `Array(...)`, `Decimal(10, 2)` | sales, ticket prices, seat types |

`ENGINE = MergeTree`, `PARTITION BY toYYYYMM(event_time)`, `ORDER BY (event_type, event_time)`: a
report reads only the event types and months it needs. Events are written with `async_insert`, so
ClickHouse batches them and a request never waits for analytics.

### Elasticsearch

One index, reached through the alias `movies`, with one document per movie (`_id` is the MongoDB id).
A build fills a new index (`movies-<random>`) from MongoDB and only then moves the alias to it,
in one step that also deletes the old index. So searches never see a half-filled index: a build
that fails, times out or is stopped leaves the alias where it was, or missing, and the next call
builds again. In each API process, calls wait for a build in progress rather than search during it.

| Field | Type | |
|---|---|---|
| `title`, `description`, `cast`, `directors` | `text` | analyzed with lowercase and accent folding, so `zukauskas` finds *Žukauskas* |
| `genres` | `text` and `keyword` | words for search, exact values for the genre filter |
| `everything` | `text` | all of the above (`copy_to`), so one query can match a director and a genre |
| `release_date` | `date` | |

A search needs every word to match `everything` (fuzzy, or as a prefix for the last word) and
ranks by which fields matched: title × 4, cast, directors and genres × 2, description × 1. The
document's version is the movie's `version` (`version_type: external`), so Elasticsearch refuses a
save that is older than the one it has.
