# Backend (apps/api) — Agent Guide

Instructions for AI coding assistants working in `apps/api`. Keep changes small and within the MVP.

## Read first

- `docs/` is the source of truth. `docs/TRIP_WIZARD_SPEC.md` wins on input rules; `docs/AI_PLANNING_ARCHITECTURE.md` defines the API contract, errors, and planning flow.
- Work from a GitHub issue; respect its "Not in scope" notes.
- Library APIs change. Check the **installed** versions (`uv.lock`, `.venv/lib/python*/site-packages/<pkg>`) before relying on memory, and heed deprecation warnings.

## Stack

Python ≥ 3.12 (local venv: 3.13), FastAPI, Pydantic v2, pydantic-settings, httpx (async), uv, Ruff, pytest. No database, no auth.

## Commands (same as CI)

```bash
uv sync                              # install (use `uv add` / `uv add --dev` for deps)
uv run uvicorn app.main:app --reload # run on :8000, docs at /docs
uv run ruff check .                  # lint (--fix to auto-fix)
uv run ruff format .                 # format
uv run pytest                        # tests
```

Run lint, format check, and tests before saying a task is done.

## Structure

| Path | Responsibility |
| --- | --- |
| `app/main.py` | `create_app(settings)`: middleware, exception handlers, routers, lifespan (shared clients) |
| `app/api/routes/` | Thin HTTP handlers: parse input, call a service, return a schema. No business logic. |
| `app/api/deps.py` | FastAPI dependencies (e.g. `GeoapifyDep`) |
| `app/schemas/` | Pydantic models = the API contract. `common.py` enums/types, `examples.py` contract examples |
| `app/services/` | Business logic and provider clients (`geoapify.py`, later `ai/`, `scheduler.py`, …) |
| `app/core/` | `config.py` settings, `exceptions.py` (`AppError` + handlers) |
| `tests/` | pytest; fixtures in `conftest.py` |

## Python and typing conventions

- Built-in generics and unions: `list[str]`, `dict[str, Any]`, `X | None`. Not `typing.List/Dict/Optional/Union`.
- `Callable`, `Iterator`, `AsyncIterator`, … from `collections.abc`, not `typing`.
- `Annotated[...]` for FastAPI params and dependencies (`Annotated[str, Query(...)]`, `Annotated[Client, Depends(...)]`).
- `enum.StrEnum` for fixed value sets.
- Pydantic v2 only: `field_validator`, `model_validator`, `ConfigDict`, `model_dump()`, `model_validate()`. Never v1 (`@validator`, `class Config`, `.dict()`, `.parse_obj()`).
- Startup/shutdown: `lifespan=` with `@contextlib.asynccontextmanager` (current FastAPI pattern), annotated `-> AsyncGenerator[None]` (`-> AsyncIterator` is deprecated with this decorator). Never `@app.on_event` (deprecated).
- Async for I/O (`async def` routes/services, `httpx.AsyncClient`); never block the event loop with sync HTTP calls.
- Type-annotate all functions. Keep functions small; comment *why*, not *what*.
- Readability (team preference): separate logical blocks with a blank line — before and after `if`/`for`/`try` blocks and before the final `return` — when a function has more than a few lines. Ruff format keeps these blank lines.

## API contract rules

- Schema changes must update, in the same change: the models, `app/schemas/examples.py`, and the JSON in `docs/AI_PLANNING_ARCHITECTURE.md`. `tests/test_contract_docs.py` fails otherwise.
- Response models extend `ResponseModel` (fields always present → non-optional TypeScript types).
- Request models use `extra="forbid"`. Cross-field rules go in `field_validator`s on the field the user must fix, so 422 errors point at that field.
- Times are `"HH:mm"` strings (`LocalTime`), dates are `date`, coordinates use `Latitude`/`Longitude`.

## Errors

- Raise `AppError(message, code=..., status_code=...)` with the documented codes only: `validation_error`, `city_not_found`, `no_places_found`, `upstream_error`, `llm_invalid_output`, `upstream_unavailable`, `configuration_error`, `internal_error`.
- Partial problems (failed route, dropped stop, missing hours) are warnings in a `200` response, not errors.
- Never return raw provider responses or exception messages to clients.

## External services and secrets

- Keys only via `Settings` (`SecretStr`), read with `settings.require_geoapify_key()` / `require_gemini_key()`. Never hard-code, log, or return keys.
- All Geoapify calls go through `GeoapifyClient` (error mapping, timeouts). Geoapify keys are in URLs: never log request URLs or raw `httpx` exceptions.
- Every external call has a timeout. No retries, except the single documented LLM retry.
- Do not use the Geoapify Route Matrix API (quota cost). The LLM must only pick from candidate places; never let it invent places, coordinates, or times.

## Tests

- No real network calls, no real keys. Use the `geoapify` fixture (`FakeGeoapify` on `httpx.MockTransport`); a fake AI provider will be added with #38.
- Build settings with `Settings(_env_file=None, ...)` so a local `.env` never affects tests.
- Each validation/business rule: at least one valid and one invalid case. Use relative dates (`utc_today() + timedelta(...)`), never fixed future dates.

## Do not add without discussing first

Databases/persistence, authentication, new external providers or paid APIs, optimization libraries (OR-Tools, …), background job queues, caching layers.
