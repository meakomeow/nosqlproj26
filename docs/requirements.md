# Cinema chain booking system: requirements

## Domain

A chain of cinemas sells tickets online. Customers browse the schedule, pick seats, buy tickets and snacks, and review movies they've seen. Staff scan tickets at the entrance. Admins manage cinemas, halls, movies and screenings, and look at analytics reports.

## Architecture

| Component | Technology | Role |
|---|---|---|
| Backend API | Python, FastAPI | REST API, business logic, OpenAPI/Swagger docs at `/docs` |
| Frontend | React + Vite | Minimal client that uses the API |
| Operational DB | MongoDB | All domain data |
| Cache, temp storage, locks | Redis | Sessions, seat holds (locks with an expiry), cached schedules and reports |
| Analytics DB | ClickHouse | Event log and reports |
| Search (optional) | Elasticsearch | Full-text movie search |

## Entities (MongoDB)

- **users**: name, surname, birth year, email, password hash, role (`customer`, `staff`, `admin`)
- **cinemas**: name, city, address, opening hours
- **halls**: cinema, name, seat layout (rows, seats, seat type: `standard`, `vip`, `wheelchair`), supported formats
- **movies**: title, description, genres, duration, age rating, release date, cast and directors, languages, poster
- **screenings**: movie, hall, start and end time, format (`2D`, `3D`, `IMAX`), language and subtitles, price list
- **orders**: user, screening, tickets, snacks, promo code, loyalty points used, total, status (`pending`, `paid`, `cancelled`, `refunded`)
- **tickets**: order, screening, seat, type (`adult`, `student`, `child`, `senior`), price, QR code, scanned at
- **products**: snacks and combos, with price and availability per cinema
- **promo_codes**: code, discount, valid period, usage limit
- **loyalty_accounts**: user, points balance, tier, points history
- **reviews**: user, movie, rating 1–10, text, created at
- **watchlists**: user, movies

## Functional requirements

- **FR1.** Users can register with name, surname, birth year and email, and then log in. Sessions are stored in Redis.
- **FR2.** Admins manage cinemas and halls. Each hall has a seat layout with seat types.
- **FR3.** Admins manage movies and schedule screenings. Screenings in the same hall can't overlap, counting a cleaning gap between them.
- **FR4.** Anyone can browse the schedule by cinema, date or movie. Schedule responses are cached in Redis, and the cache is cleared when screenings change.
- **FR5.** Choosing a seat holds it for 10 minutes using a Redis lock with an expiry (`SET NX EX`). Seats held by others show as unavailable. A seat can never be sold twice.
- **FR6.** At checkout, users pick a ticket type for each seat and can add snacks, a promo code and loyalty points. Payment is simulated. Each ticket gets a QR code, and paying earns loyalty points.
- **FR7.** Users can cancel an order and get a refund up to 2 hours before the screening. The seats become free again.
- **FR8.** Staff scan tickets at the entrance. A ticket can be scanned only once, and only for its own screening.
- **FR9.** Users who attended a screening of a movie can review it, once per movie. Each movie's average rating is cached in Redis.
- **FR10.** Users can keep a watchlist of movies.
- **FR11.** Users can download an archive of their data: profile, orders, tickets, reviews and watchlist.
- **FR12. Analytics.** The system records events in ClickHouse: logins, movie page views, schedule views, seat holds, expired holds, purchases, cancellations and ticket scans. Admins can see these reports:
  - tickets sold and revenue by period (day, week, month), cinema and movie
  - occupancy (% of seats sold) by screening, hall, weekday and time of day
  - most popular movies and genres
  - a conversion funnel: movie view → seat hold → purchase, and how many holds expire without a purchase
  - snack attach rate (share of orders that include snacks) and average snack spend
  - average ticket price and the mix of ticket types
  - audience by age group and genre
  - new user registrations by period

  Report endpoints cache their results in Redis.
- **FR13 (optional). Search.** Full-text search of movies by title, description, cast and genre, with typo tolerance (Elasticsearch).

## Demo plan (3–4 min)

1. Browse the schedule and open a movie.
2. Hold seats in two browser windows to show that a held seat is locked for the other user.
3. Check out with snacks and a promo code, and get QR tickets.
4. Scan a ticket, then scan it again to show it's rejected.
5. Leave a review.
6. Open the analytics reports, based on seeded historical data.
