# nosqlproj26: Cinema booking system

A cinema chain booking system for the NoSQL course. Scope and requirements: [docs/requirements.md](docs/requirements.md).

| Part | Stack |
|---|---|
| `backend/` | Python, FastAPI, MongoDB (PyMongo async), Redis, ClickHouse |
| `frontend/` | React + TypeScript + Vite |
| `docker-compose.yml` | MongoDB, Redis, ClickHouse |

## Running locally

Requirements: Python 3.12+, Node 20+, Docker Desktop.

**1. Databases**

```sh
docker compose up -d
```

**2. Backend** (http://localhost:8000; API docs at http://localhost:8000/docs)

```sh
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # macOS/Linux: cp .env.example .env
fastapi dev app/main.py
```

Run the tests with `pytest`.

**3. Frontend** (http://localhost:5173)

```sh
cd frontend
npm install
npm run dev
```

The dev server forwards `/api/*` to the backend, so `fetch('/api/health')` calls `http://localhost:8000/health`.

`GET /health` shows whether MongoDB, Redis and ClickHouse are reachable. The start page displays the result.
