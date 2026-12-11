# Development plan

The plan splits the work into steps. Each step is one branch and one pull request that the other team member reviews, and each ends with something that runs and is tested. Requirements (FR1–FR13) are in [requirements.md](requirements.md).

## Conventions

- Everything in the repository is in English: code, comments, docs, commit messages and pull requests.
- One branch per step, for example `feat/auth` or `feat/checkout`. Merge to `main` only through a reviewed pull request.
- Backend code is split into layers. Routers only handle HTTP, services hold the business rules, repositories are the only code that talks to the databases.
- Every rule from the "Conflicting data" table in the requirements gets a test that breaks it on purpose and expects 409.

## Backend layout

```
backend/app/
├── main.py, config.py, dependencies.py (wiring), errors.py (error responses)
├── db/            # clients.py, collections.py (MongoDB validators and indexes), init_db.py
├── domain/        # entities with their rules (Screening, Hall, Order, ...) and domain errors
├── repositories/  # one class per MongoDB collection, plus Redis, ClickHouse and Elasticsearch stores
├── services/      # business logic: auth, catalogue, schedule, seats, orders, tickets, reviews, reports
├── schemas/       # Pydantic request and response models
└── routers/       # FastAPI endpoints, one module per area
```

## Steps

### Step 0. Project skeleton (done)

FastAPI app, MongoDB, Redis and ClickHouse in Docker Compose, `/health`, React start page.

### Step 1. Foundations (done)

- Create the layers above and a base repository class.
- `init_db.py`: create every MongoDB collection with its `$jsonSchema` validator and indexes, run on startup.
- Domain errors (`NotFound`, `Conflict`, `Forbidden`, `ValidationFailed`) mapped to HTTP codes in one exception handler, with one JSON error format.
- Test setup: pytest fixtures that use a separate test database and clean it between tests.

**Done when:** the app starts, collections and indexes exist, and a test shows that an invalid document is rejected by the validator.

### Step 2. Users and sessions, FR1 (done)

- Register, log in, log out, get the current user. Passwords hashed with argon2.
- Sessions: random token stored in Redis with a TTL, sent as `Authorization: Bearer`.
- Dependencies for the current user and for a required role (`customer`, `staff`, `admin`).
- Unique email index (case-insensitive).

**Done when:** tests cover registration, a duplicate email (409), login, logout and role checks.

### Step 3. Cinemas, halls and movies (FR2, part of FR3) (done)

- Admin CRUD for cinemas, halls with seat layouts, and movies.
- Hall layout validation: unique seat ids, known seat types.
- Optimistic locking: every update sends the `version` it read and gets 409 if someone changed the document first.
- Public endpoints to list and read cinemas, halls and movies.

**Done when:** tests cover CRUD, layout validation and a version conflict.

### Step 4. Screenings and schedule (FR3, FR4) (done)

- Admin creates and cancels screenings. Start time must be on the 15-minute grid. The service computes `end` and the list of occupied 15-minute `slots`, including cleaning.
- Overlap protection by the unique partial index `{hall_id, slots}`. Cancelling a screening frees its slots.
- Schedule by cinema, date or movie, and the movie page (movie plus upcoming screenings).
- Redis cache for schedule and movie page responses, cleared when screenings or movies change.

**Done when:** tests show an overlapping screening gets 409, a cancelled screening frees its time, and the second schedule request is a cache hit.

### Step 5. Seat map and holds (FR5) (done)

- Seat map of a screening: hall layout, plus seats sold (from paid orders) and seats held (from Redis).
- Hold and release a seat: `SET hold:{screening}:{seat} {user} NX EX 600`. Only the holder can release it.
- Rules: the screening hasn't started, the seat exists, at most 8 holds per user per screening.

**Done when:** tests show a second user can't hold a held seat, and the hold disappears after its TTL.

### Step 6. Checkout, orders and refunds (FR6, FR7) (done)

- Promo codes: admin creates them; checkout reserves a use with a conditional `$inc` and gives it back if the order fails.
- Checkout: check the user's holds, compute prices, insert one paid order with all tickets embedded, each with a unique QR code. The unique partial index `{screening_id, tickets.seat}` rejects any seat that is already sold. Then delete the holds.
- My orders, one order with its tickets.
- Refund: one conditional update that only matches a paid order more than 2 hours before the screening. The order keeps a copy of the screening start for this. Admin cancelling a screening refunds all its orders.
- `scripts/race_test.py`: 50 parallel holds and 50 parallel checkouts of the same seat, then 50 parallel inserts straight into MongoDB.

**Done when:** tests cover a sold seat (409), a used-up promo code (409), a late refund (409), a repeated refund (409), and the race script shows exactly one success.

### Step 7. Ticket scanning (FR8) (done)

- Staff scan a QR code for a chosen screening. One conditional update marks the ticket scanned only if it belongs to that screening, the order is paid, it hasn't been scanned and the screening starts within 2 hours (when refunds close).

**Done when:** tests show a second scan and a scan for the wrong screening both get 409.

### Step 8. Reviews, watchlist and data export (FR9, FR10, FR11) (done)

- Reviews: only users with a scanned ticket for the movie, one per movie (unique index). Average rating cached in Redis and cleared on a new review.
- Watchlist: add with `$addToSet`, remove with `$pull`.
- Data export: one JSON file with the profile, orders with tickets, reviews and watchlist.

**Done when:** tests cover a duplicate review (409), a review without a visit (403) and the export contents.

### Step 9. Events and analytics (FR12) (done)

- ClickHouse `events` table, created on startup (or on first use if ClickHouse was down then). One wide row per event that already carries what reports group by (genres, cinema, hall size, buyer's birth year), so reports never join.
- An event recorder used by the services: registration, login, movie page view, schedule view, seat hold, purchase, refund, ticket scan, plus screening scheduled and cancelled for occupancy. Each event is written in a background task with ClickHouse `async_insert`, so recording never slows down or fails a request.
- Report endpoints under `/admin/reports` for the 7 reports in the requirements, admin only, cached in Redis for 60 seconds.

**Done when:** each report returns correct numbers for a small known set of test events.

### Step 10. Seed data (done)

- `scripts/seed.py`: 3 cinemas, about 8 halls, about 30 movies, 2 weeks of screenings ahead, a few hundred users, and 3 months of past orders and matching events so the reports look real.
- Fixed demo accounts for a customer, a staff member and an admin.

**Done when:** one command fills an empty database and all reports show data.

### Step 11. Frontend (done)

Minimal pages that use the API:

- schedule and movie page
- seat map with holds (refreshes every few seconds) and checkout with a promo code
- my orders with QR tickets and refund
- staff scan page (type or paste a QR code)
- reviews and watchlist on the movie page
- admin reports page with simple charts

Admin data entry can stay in Swagger (`/docs`).

**Done when:** the whole demo plan from the requirements works in the browser.

### Step 12. API documentation and presentation (done, except the rehearsal)

- Summaries, descriptions and examples on every endpoint, so `/docs` reads well. Export `docs/openapi.json`.
- Architecture and data model diagrams for the slides: [architecture.md](architecture.md).
- Slides outline and demo script: [demo.md](demo.md). Rehearse the 3–4 minute demo on seeded data.

**Done when:** the presentation fits in 10 minutes and the demo runs from a clean `docker compose up`.

### Step 13. Search (FR13) (done)

- Elasticsearch in Docker Compose (one node, no security, like the other local databases) and a `movies` index with an accent-folding analyzer.
- `GET /movies/search?q=`: every word has to match some field, with up to 1 typo in words of 4–7 letters and 2 in longer ones; the last word may be unfinished. Title matches rank first. Elasticsearch returns ids; the movies themselves are read from MongoDB, so results are never out of date.
- Saving or deleting a movie updates the index. Each document carries the movie's `version` as an external version, so an older save that arrives late can't overwrite a newer one.
- Search is optional, like analytics: if Elasticsearch is down, search answers 503 and movie saves still succeed. A missing index is created and filled from MongoDB on first use; `scripts/reindex.py` rebuilds it, and the seed script calls it.
- Frontend: a Search page that updates while typing.

**Done when:** tests cover typos, unfinished words, ranking, index updates on save and delete, an out-of-order save, a wiped index and Elasticsearch being down.

## Order and split

| Step | Depends on | Suggested owner |
|---|---|---|
| 1. Foundations | 0 | together |
| 2. Users and sessions | 1 | A |
| 3. Cinemas, halls, movies | 1 | B |
| 4. Screenings and schedule | 3 | B |
| 5. Seat map and holds | 2, 4 | A |
| 6. Checkout, orders, refunds | 5 | A |
| 7. Ticket scanning | 6 | A |
| 8. Reviews, watchlist, export | 6 | B |
| 9. Events and analytics | 2 | B |
| 10. Seed data | 6, 9 | B |
| 11. Frontend | API of each area as it lands | A and B |
| 12. API docs and presentation | 11 | together |
| 13. Search | 3 | A |

A owns the booking path (users, holds, orders, scanning). B owns the catalogue, schedule, analytics and seed data. Steps 2 and 3 can run in parallel right after step 1.
