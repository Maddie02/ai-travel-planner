# API (Backend)

Python + FastAPI backend for the AI Travel Planner.

Generates itineraries with the Gemini API using real places and routes from
Geoapify. No database for the MVP (see `docs/AI_PLANNING_ARCHITECTURE.md`).

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) for dependency management

## Setup

From `apps/api`:

```bash
uv sync                 # creates .venv and installs locked dependencies
cp .env.example .env    # then fill in your API keys
```

## Configuration

Settings are read from environment variables or `apps/api/.env` (see `.env.example`).

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `CORS_ORIGINS` | No | `http://localhost:3000` | Comma-separated frontend origins allowed to call the API |
| `GEOAPIFY_API_KEY` | For city search / generation | — | Geoapify free-plan key |
| `AI_PROVIDER` | No | `gemini` | `gemini`, or `fake` to plan without an LLM key (picks places in list order) |
| `GEMINI_API_KEY` | For generation | — | Gemini free-tier key |
| `GEMINI_MODEL` | No | `gemini-3.1-flash-lite` | Gemini model name (see note below) |
| `GEOAPIFY_TIMEOUT_SECONDS` / `GEMINI_TIMEOUT_SECONDS` | No | `10` / `30` | Provider call timeouts |
| `ENVIRONMENT`, `DEBUG`, `APP_NAME` | No | `local`, `false`, … | General app settings |

- The app starts without API keys (useful for tests and CI) and logs a warning. Endpoints that need a missing key return `500` with code `configuration_error` naming the variable.
- Keys are stored as secrets: they never appear in logs, `repr`, or responses. They live only in the backend — never put them in frontend (`NEXT_PUBLIC_*`) variables.
- `.env` is git-ignored; only `.env.example` is committed.
- Model choice (tested Dec 2026 on a free-tier key): `gemini-2.5-flash` is no longer available to new keys; `gemini-3.5-flash` took 30–90 s and timed out; `gemini-3.1-flash-lite` and `gemini-3.5-flash-lite` answered in ~2 s with valid plans. Use a `*-flash-lite` model.
- Tests ignore your local `.env` and never call real providers.

## Run locally

```bash
uv run uvicorn app.main:app --reload
```

Or activate the virtualenv first and run uvicorn directly:

```bash
source .venv/bin/activate
uvicorn app.main:app --reload
```

- API: http://localhost:8000
- Health check: http://localhost:8000/health
- OpenAPI docs: http://localhost:8000/docs
- City search (needs `GEOAPIFY_API_KEY`): http://localhost:8000/api/destinations/search?q=Lisb
- Dev test page for city search + candidate places (only when `ENVIRONMENT=local`): http://localhost:8000/dev/places

## Lint, format, and test

```bash
uv run ruff check .     # lint (add --fix to auto-fix)
uv run ruff format .    # format
uv run pytest           # tests (no real API calls, no keys needed)
```

## Project structure

```
apps/api/
├── app/
│   ├── main.py            # App factory, router + exception handler registration
│   ├── api/
│   │   ├── router.py      # Aggregates all route modules
│   │   └── routes/        # HTTP endpoints (thin, delegate to services)
│   ├── core/
│   │   ├── config.py      # Settings (pydantic-settings, reads env / .env)
│   │   └── exceptions.py  # AppError + global exception handlers
│   ├── schemas/           # Pydantic request/response models
│   └── services/          # Business logic
├── tests/                 # pytest suite (TestClient fixture in conftest.py)
├── pyproject.toml
└── uv.lock
```

## Managing dependencies

```bash
uv add <package>          # runtime dependency
uv add --dev <package>    # dev/test dependency
```
