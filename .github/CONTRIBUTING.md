# Contributing

## Workflow

- Pick an issue from the board (**Todo → In Progress → Done**). Issues are split into `[FE]` and `[BE]`; check the dependencies listed in the issue first.
- Branch from `main`: `feat/<issue>-<short-name>`, `fix/<issue>-<short-name>`, or `docs/<short-name>`.
- Commit messages use conventional prefixes: `feat(web): …`, `feat(api): …`, `fix(…)`, `docs: …`, `chore: …`.
- Open a PR into `main` using the template and link the issue (`Closes #N`). CI must be green before merging.
- If you change the API contract, update the Pydantic models and `docs/AI_PLANNING_ARCHITECTURE.md` in the same PR.

## Checks (same as CI)

**Frontend** (`apps/web`):

```bash
npm run lint
npm run format:check   # npm run format to fix
npm run typecheck
npm run build
```

After `npx shadcn@latest add …`, run `npm run format`; generated components are not Prettier-formatted.

**Backend** (`apps/api`):

```bash
uv run ruff check .          # uv run ruff check --fix . to fix
uv run ruff format --check . # uv run ruff format . to fix
uv run pytest
```

## API keys and external services

- Keys live only in `apps/api/.env` (git-ignored). Never commit them, never put them in `NEXT_PUBLIC_*` variables.
- CI runs without any keys. Tests must mock Geoapify and Gemini (or use the fake AI provider) and never call the real APIs.
- The frontend builds and runs against mock responses (`NEXT_PUBLIC_USE_MOCKS=true`) when the backend is not available.
