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

```mermaid
erDiagram
    users {
        ObjectId _id
        string name
        string surname
        int birth_year
        string email "unique"
        string password_hash
        string role "customer, staff, admin"
        ObjectId[] watchlist "movie ids"
        date created_at
    }
    cinemas {
        ObjectId _id
        string name "unique per city"
        string city
        string address
        object opening_hours "open, close"
        int version
    }
    halls {
        ObjectId _id
        ObjectId cinema_id
        string name "unique per cinema"
        string[] formats "2D, 3D, IMAX"
        Row[] layout "embedded"
        int version
    }
    Row {
        string row "A, B, ..."
        Seat[] seats "number, type"
    }
    movies {
        ObjectId _id
        string title
        string[] genres
        int duration_min
        string age_rating
        date release_date
        string[] languages
        CastMember[] cast "embedded"
        string[] directors
        int version
    }
    screenings {
        ObjectId _id
        ObjectId movie_id
        ObjectId hall_id
        ObjectId cinema_id "copied from the hall"
        date starts_at
        date ends_at
        string format
        string language
        object prices "per seat type"
        string status "scheduled, cancelled"
        date[] slots "15-minute slots, unique per hall"
        int version
    }
    orders {
        ObjectId _id
        ObjectId user_id
        ObjectId screening_id
        date screening_starts_at "copied, for the refund deadline"
        Ticket[] tickets "1 to 8, embedded"
        string promo_code
        int discount_percent
        decimal total
        string status "paid, refunded"
        date created_at
    }
    Ticket {
        string code "unique, the QR code"
        string seat "unique per screening while paid"
        string seat_type
        decimal price
        date scanned_at
    }
    promo_codes {
        ObjectId _id
        string code "unique"
        int discount_percent
        date valid_from
        date valid_to
        int usage_limit
        int used
    }
    reviews {
        ObjectId _id
        ObjectId user_id "unique with movie_id"
        ObjectId movie_id
        int rating "1 to 10"
        string text
        date created_at
    }

    cinemas ||--o{ halls : has
    halls ||--|{ Row : "embeds"
    halls ||--o{ screenings : "shows"
    movies ||--o{ screenings : "is shown in"
    screenings ||--o{ orders : "sold in"
    users ||--o{ orders : places
    orders ||--|{ Ticket : "embeds"
    users ||--o{ reviews : writes
    movies ||--o{ reviews : "is reviewed in"
    users }o--o{ movies : "watchlist"
    orders }o--o| promo_codes : "uses"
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
