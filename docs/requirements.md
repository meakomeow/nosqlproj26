# Cinema chain booking system: requirements

## Domain

A chain of cinemas sells tickets online. Customers browse the schedule, pick seats, buy tickets and review movies they've seen. Staff scan tickets at the entrance. Admins manage cinemas, halls, movies and screenings, and look at analytics reports.

## Architecture

| Component | Technology | Role |
|---|---|---|
| Backend API | Python, FastAPI | REST API, business logic, OpenAPI/Swagger docs at `/docs` |
| Frontend | React + Vite | Minimal client that uses the API |
| Operational DB | MongoDB (single server, no replica set) | All domain data, data integrity through indexes and validators |
| Cache, temp storage, locks | Redis | Sessions, seat holds (locks with an expiry), cached schedules, ratings and reports |
| Analytics DB | ClickHouse | Event log and reports |
| Search | Elasticsearch | Full-text movie search |

## Entities (MongoDB)

Each entity is one collection. Data that is always read together with its parent is embedded in it.

- **users**: name, surname, birth year, email, password hash, role (`customer`, `staff`, `admin`), watchlist (embedded list of movie ids)
- **cinemas**: name, city, address, opening hours
- **halls**: cinema, name, supported formats, seat layout (embedded: rows, seats, seat type `standard`, `vip` or `wheelchair`)
- **movies**: title, description, genres, duration, age rating, release date, languages, poster, cast and directors (embedded)
- **screenings**: movie, hall, start and end time, format (`2D`, `3D`, `IMAX`), language and subtitles, price per seat type, status (`scheduled`, `cancelled`), time slots (see "Conflicting data")
- **orders**: user, screening, screening start (copied, for the refund deadline and when scanning opens), promo code, discount, total, status (`paid`, `refunded`), created at, tickets (embedded: seat, seat type, price, QR code, scanned at)
- **promo_codes**: code, discount %, valid period, usage limit, times used
- **reviews**: user, movie, rating 1–10, text, created at

## Functional requirements

- **FR1.** Users can register with name, surname, birth year and email, and then log in. Sessions are stored in Redis.
- **FR2.** Admins manage cinemas and halls. Each hall has a seat layout with seat types.
- **FR3.** Admins manage movies and schedule screenings. Screenings start on a 15-minute grid, and screenings in the same hall can't overlap, counting a 15-minute cleaning gap after each. Admins can cancel a screening, which refunds its orders.
- **FR4.** Anyone can browse the schedule by cinema, date or movie, and open a movie page. Schedule and movie page responses are cached in Redis, and the cache is cleared when screenings or movies change.
- **FR5.** Choosing a seat holds it for 10 minutes with a Redis lock that has an expiry (`SET NX EX`). Seats held by others or sold show as unavailable. A seat can never be sold twice, even if Redis loses the hold.
- **FR6.** At checkout, users buy their held seats (up to 8 per order) and can apply a promo code. Payment is simulated, so a successful checkout creates a paid order. Each ticket gets a QR code.
- **FR7.** Users can cancel an order and get a refund up to 2 hours before the screening. The seats become free again.
- **FR8.** Staff scan tickets at the entrance. A ticket can be scanned only once, only for its own screening, and only from 2 hours before it starts, when refunds close, so a ticket that was let in can't be refunded.
- **FR9.** Users who attended a screening of a movie can review it, once per movie. Each movie's average rating is cached in Redis.
- **FR10.** Users can keep a watchlist of movies.
- **FR11.** Users can download an archive of their data: profile, orders with tickets, reviews and watchlist.
- **FR12. Analytics.** The system records events in ClickHouse: registrations, logins, movie page views, schedule views, seat holds, purchases, cancellations and ticket scans. Admins can see these reports:
  - tickets sold and revenue by period (day, week, month), cinema and movie
  - occupancy (% of seats sold) by screening, hall, weekday and time of day
  - most popular movies and genres
  - a conversion funnel: movie view → seat hold → purchase, including the share of holds that never became a purchase
  - average order total and the mix of seat types sold
  - audience by age group and genre
  - new user registrations by period

  Report endpoints cache their results in Redis.
- **FR13. Search.** Full-text search of movies by title, description, cast and genre, with typo tolerance (Elasticsearch). The API updates the search index when it saves a movie.

## Conflicting data

Every rule that two users could break at the same time is enforced by MongoDB itself, with a unique index or a single-document atomic update. None of them needs a multi-document transaction, so MongoDB runs as a single server without a replica set. Redis holds and locks improve the user experience, but correctness never depends on them.

| Conflict | How MongoDB prevents it | API response |
|---|---|---|
| Two users buy the same seat | Unique index `{screening_id, tickets.seat}` on orders, partial on `status: "paid"`. An order with all its tickets is one document, so one insert either gets every seat or none. | 409 with the taken seats |
| A refunded seat is bought again | Refunding sets `status: "refunded"`, which takes the order out of the partial index, so its seats are free | — |
| Two screenings overlap in one hall | Each screening stores the 15-minute slots it occupies (start to end plus cleaning). Unique index `{hall_id, slots}`, partial on `status: "scheduled"`, rejects a second screening on any taken slot. Cancelling a screening frees its slots. | 409 |
| Promo code used past its limit | `updateOne({code, used: {$lt: limit}, valid period}, {$inc: {used: 1}})`. If the order insert then fails, the use is given back with `$inc: {used: -1}`. | 409 |
| A ticket is scanned twice | `updateOne` that matches the ticket only while `scanned_at` is empty, the screening is the staff member's current one and it starts within 2 hours, then sets `tickets.$.scanned_at` | 409 |
| A refund races the 2-hour deadline or a second refund | The order keeps a copy of the screening start. `updateOne({_id, status: "paid", screening_starts_at: {$gt: now + 2h}}, {$set: {status: "refunded"}})` | 409 |
| Two reviews of one movie by one user | Unique index `{user_id, movie_id}` on reviews | 409 |
| Two accounts with one email | Unique index on `email`, case-insensitive collation | 409 |
| The same movie added to a watchlist twice | `$addToSet` | 200, no duplicate |
| Two admins edit the same movie, hall or screening | Each document has a `version`. An update matches only the version the admin read and increments it. | 409, reload and retry |
| Unique ticket QR codes | Unique index on `tickets.code` | — |

Rules that only concern one document (at most 8 tickets, no seat twice in one order, the seat exists in the hall) are checked by the API. A MongoDB `$jsonSchema` validator on each collection rejects documents with missing fields, wrong types or unknown statuses, even if they come from a bug or a manual insert. Request bodies are validated by Pydantic, which also blocks NoSQL operator injection such as `{"$ne": null}` in place of a string.

## Demo plan (3–4 min)

1. Browse the schedule and open a movie, showing a cache miss, then a hit.
2. Hold seats in two browser windows to show that a held seat is unavailable to the other user.
3. Run a script that sends 50 parallel purchases of the same seat: exactly one succeeds and the others get 409.
4. Check out with a promo code and get QR tickets.
5. Scan a ticket, then scan it again to show it's rejected.
6. Leave a review.
7. Open the analytics reports, based on seeded historical data.
8. If there's time: search movies with typos ("brokn rivr").
