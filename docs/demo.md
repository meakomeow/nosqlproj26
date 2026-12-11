# Presentation and demo

A 10-minute talk: about 6 minutes of slides, then a 3–4 minute live demo that follows the
[demo plan](requirements.md#demo-plan-34-min). Diagrams are in [architecture.md](architecture.md).

## Slides (about 6 minutes)

| # | Slide | Time | Say |
|---|---|---|---|
| 1 | Cinema chain booking system | 0:20 | Who we are; customers book seats, staff scan tickets, admins see reports. |
| 2 | Four databases, four jobs | 1:00 | The system diagram and the "why this store" table. MongoDB for the domain, Redis for things that expire, ClickHouse for analytics, Elasticsearch for search. |
| 3 | Data model | 1:30 | The MongoDB diagram. An order embeds its tickets, a hall embeds its seats, so each is one atomic write. |
| 4 | Conflicts without transactions | 1:30 | The [conflict table](requirements.md#conflicting-data): a seat sold twice, overlapping screenings, promo code limits, double scans. Each is a unique index or a conditional `updateOne`. Redis holds are for the user experience; correctness doesn't depend on them. |
| 5 | Buying a ticket | 0:45 | The sequence diagram: `SET NX EX` hold, then the order insert guarded by the unique index. |
| 6 | Analytics and search | 0:45 | One wide ClickHouse table, events written asynchronously, 7 reports cached for 60 seconds. Elasticsearch for movie search with typos; MongoDB stays the source of truth. |

## Before the presentation

1. Start from a clean state and seed, about a minute in total (`down -v` deletes all local data):

   ```sh
   docker compose down -v
   docker compose up -d --build
   docker compose exec backend python -m scripts.seed --reset
   ```

2. Open two browser windows side by side: a normal one and a private one (separate logins).
   - Window A: http://localhost:5173, logged in as `customer@example.com` / `demo12345`.
   - Window B (private): logged in as `staff@example.com` / `demo12345`.
3. A terminal ready with `docker compose exec backend python scripts/race_test.py`.
4. Zoom the browser to about 125 % so the room can read it.

## Demo script (3–4 minutes)

| Step | Where | Do | Point out |
|---|---|---|---|
| 1. Cache | A: Schedule | Pick **Tomorrow**, then press **Today** and **Tomorrow** again. Open a movie. | The badge says *Redis cache: miss*, then *hit*. Same on the movie page. |
| 2. Holds | A, then B | In A, open a screening that starts within the next 2 hours (tickets can be scanned only from then, step 5) and click two free seats. In B, open the same screening (copy the URL). | In B the seats are amber, *held by someone else*, and can't be clicked. The page refreshes every 3 seconds. |
| 3. Race | Terminal | Run the race test. | 50 holds of one seat: 1 × 201, 49 × 409. 50 checkouts: exactly one order. 50 direct inserts into MongoDB: 49 rejected by the unique index. *Every seat was sold exactly once.* |
| 4. Checkout | A | Back on the seat page, type `WELCOME10`, press **Buy**. | My orders: the 10 % discount, QR codes, the refund deadline 2 hours before the start. Scanning opens at that same moment, so a ticket that was let in can't be refunded. |
| 5. Scan | B: Scan tickets | Choose the screening, paste the ticket code from A (under its QR code), **Scan**. Scan it again. | First *Let in: seat …*, then *This ticket has already been scanned* (409). |
| 6. Review | A | The ticket scanned in step 5 counts as a visit. Open that movie, give 9/10 and a sentence, **Post review**. | The review is first in the list, and the average rating updates: posting cleared the cached rating. |
| 7. Reports | A: log out, log in as `admin@example.com` / `admin12345`, **Reports** | Switch **Last 7 / 30 / 90 days**, **By weekday** and **By hour**. | The seeded week from ClickHouse: revenue, occupancy, popular movies and genres, the funnel, seat types, audience by age and genre. For 3 months of history, seed with `--reset --days-back 90`. |

If there's time: **Search** and type `godfater`, `howls movng cas` or `amelie`: Elasticsearch finds *The Godfather*,
*Howl's Moving Castle* and *Amélie* despite the typos, the unfinished word and the missing accent. `/docs` (Swagger) shows every endpoint with its error codes, and **Authorize**
with a token from `POST /auth/login` lets the audience try one.

## If something goes wrong

| Problem | Fix |
|---|---|
| Every request is 503 right after `up` | MongoDB setup is still running; wait a few seconds. `/health` shows each database. |
| No screening later today | Use **Tomorrow**; skip the scan step or scan in B by choosing that screening on its day. Re-seeding makes new screenings around today. |
| Reports say analytics is unavailable | ClickHouse isn't up yet. Everything else works; try again in a few seconds. |
| Search says it isn't reachable | Elasticsearch takes about 30 seconds to start. Everything else works meanwhile. |
| A seat stays held | Holds expire after 10 minutes, or click it again in the window that holds it. |
