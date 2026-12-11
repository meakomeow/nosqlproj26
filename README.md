# nosqlproj26: Cinema booking system

A cinema chain booking system for the NoSQL course.

- Scope and requirements: [docs/requirements.md](docs/requirements.md)
- Development plan and steps: [docs/plan.md](docs/plan.md)
- Architecture and data model diagrams: [docs/architecture.md](docs/architecture.md)
- Presentation and demo script: [docs/demo.md](docs/demo.md)
- API reference: http://localhost:8000/docs when running, or [docs/openapi.json](docs/openapi.json)

| Part | Stack |
|---|---|
| `backend/` | Python 3.12, FastAPI, MongoDB (PyMongo async), Redis, ClickHouse, Elasticsearch |
| `frontend/` | React + TypeScript + Vite |
| `docker-compose.yml` | MongoDB, Redis, ClickHouse, Elasticsearch, backend and frontend |

## Running

The only requirement is Docker Desktop. Everything else runs in containers with pinned versions, so every team member sees the same thing.

```sh
docker compose up --build
```

| What | Where |
|---|---|
| Frontend | http://localhost:5173 |
| API | http://localhost:8000 |
| API docs (Swagger) | http://localhost:8000/docs |
| Health of all databases | http://localhost:8000/health |

Code changes reload automatically: `backend/` and `frontend/` are mounted into the containers.

On startup the backend creates every MongoDB collection with its validator and indexes (`backend/app/db/collections.py`). Until that's done, every route except `/health` answers 503, and setup is retried in the background, so nothing is written to a collection without its rules.

For local development, `docker-compose.yml` also creates an admin account: `admin@example.com` / `admin12345`. It's off by default (`DEV_ADMIN_EMAIL` empty), so never set it in a real deployment.

### Demo data

```sh
docker compose exec backend python -m scripts.seed --reset
```

Deletes all data and fills the databases with 3 cinemas, 8 halls, 30 movies, a week of screenings starting today, about 300 customers, a small number of orders (about €700 for the week, so a purchase made during the demo stands out in the reports; `--sales 1` gives a realistic volume) and the matching analytics events (takes about 15 seconds). Without `--reset` it refuses to run on a database that has data. Demo accounts, password `demo12345`: `customer@example.com` (an upcoming order) and `staff@example.com`. Promo codes: `WELCOME10`, `WINTER20`.

### Using the app

Open http://localhost:5173 and log in with a demo account.

| Who | Pages |
|---|---|
| Anyone | Schedule by day and cinema, movie search, movie pages with ratings and reviews, seat maps |
| Customer | Hold seats and buy with a promo code, My orders (QR tickets, refunds), reviews, watchlist, data download |
| Staff | Scan tickets: choose today's screening, type or paste the code under a ticket's QR code |
| Admin (`admin@example.com` / `admin12345`) | Reports: sales, occupancy, popular movies and genres, funnel, seat types, audience, registrations |

Admins add cinemas, halls, movies, screenings and promo codes in the API docs (`/docs`): press
**Authorize** and paste the `access_token` from `POST /auth/login`. Every request body there has a
working example.

### Tests

With the containers running:

```sh
docker compose exec backend pytest
```

Tests use their own MongoDB database (`cinema_test`), Redis database (15), ClickHouse database (`cinema_test`) and Elasticsearch index (`movies_test`), so they don't touch your data.

Frontend type check and lint: `docker compose exec frontend sh -c "npx tsc -b && npm run lint"`.

### API spec

After changing an endpoint, update the exported spec (a test checks that every endpoint has a summary, a description and valid examples):

```sh
docker compose exec -T backend python -m scripts.export_openapi > docs/openapi.json
```

### Search index

Saving a movie updates the Elasticsearch index, and an index that's missing is built from MongoDB on the first search. If a movie was saved while Elasticsearch was down, rebuild the index:

```sh
docker compose exec backend python -m scripts.reindex
```

Elasticsearch takes about 30 seconds to start; the rest of the API doesn't wait for it.

### Race test (for the demo)

```sh
docker compose exec backend python scripts/race_test.py
```

Creates a fresh screening and has 50 users go for the same seat at once: 50 parallel holds, then 50 parallel checkouts, then 50 paid orders inserted straight into MongoDB. Each seat ends up sold exactly once. It writes to the development database.

### Useful commands

| Command | What it does |
|---|---|
| `docker compose up -d --build` | Start everything in the background |
| `docker compose logs -f backend` | Follow the backend log |
| `docker compose up -d --build backend` | Rebuild the backend after changing `requirements.txt` |
| `docker compose down` | Stop everything, keep the data |
| `docker compose down -v` | Stop everything and delete all data |

## Working together

- Everything in the repository is in English: code, comments, docs, commits and pull requests.
- One branch and one pull request per step of [docs/plan.md](docs/plan.md); the other team member reviews it.
- After pulling, run `docker compose up -d --build`. Validators and indexes are applied on startup, so your database matches the code.
- Python libraries are pinned in `backend/requirements.txt` and npm packages in `frontend/package-lock.json`. Change them only in a pull request.
- `.gitattributes` keeps line endings the same on Windows and macOS.

## Running without Docker for the backend (optional)

Start only the databases with `docker compose up -d mongo redis clickhouse elasticsearch`, then:

```sh
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # macOS/Linux: cp .env.example .env
fastapi dev app/main.py
```
