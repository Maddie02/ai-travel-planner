# Web (Frontend)

Next.js + TypeScript frontend for the AI Travel Planner: landing page, 4-step trip
wizard, and the generated itinerary with a MapLibre map (OpenFreeMap tiles).

Specs: [`docs/`](../../docs). Design reference: [`docs/design/`](../../docs/design).

## Stack

- Next.js 16 (App Router, `src/` directory, Turbopack)
- TypeScript, ESLint
- Tailwind CSS v4
- shadcn/ui (Base UI primitives, `lucide-react` icons)

## Requirements

- Node.js 20.9+ (LTS recommended)
- npm

## Setup

From `apps/web`:

```bash
npm install
cp .env.example .env.local
```

## Configuration

| Variable                | Default                            | Purpose                                          |
| ----------------------- | ---------------------------------- | ------------------------------------------------ |
| `NEXT_PUBLIC_API_URL`   | `http://localhost:8000`            | Backend base URL                                 |
| `NEXT_PUBLIC_USE_MOCKS` | `false` (`true` in `.env.example`) | Use static mock responses instead of the backend |

All `NEXT_PUBLIC_*` values are bundled into browser code. **Never put API keys here**;
Gemini and Geoapify keys belong only in `apps/api/.env`. Read config through
`src/lib/env.ts`.

## Run locally

```bash
npm run dev        # http://localhost:3000
```

To call the real backend, run the API (see `apps/api/README.md`) and set
`NEXT_PUBLIC_USE_MOCKS=false`. The backend allows `http://localhost:3000` via CORS by default.

## Scripts

```bash
npm run dev        # development server
npm run build      # production build
npm start          # serve the production build
npm run lint       # ESLint
npm run format     # Prettier (format:check in CI)
npm run typecheck  # TypeScript, no emit
```

## Project structure

```
apps/web/
├── src/
│   ├── app/
│   │   ├── layout.tsx     # Root layout: fonts, header, <main>
│   │   ├── page.tsx       # Landing page (/)
│   │   ├── plan/          # Trip wizard (/plan)
│   │   └── trip/          # Generated itinerary (/trip)
│   ├── components/
│   │   ├── ui/            # shadcn/ui components (add with `npx shadcn@latest add <name>`)
│   │   └── site-header.tsx
│   └── lib/
│       ├── env.ts         # Public runtime config
│       └── utils.ts       # `cn` class-name helper
├── components.json        # shadcn/ui config
└── .env.example
```

## Adding UI components

```bash
npx shadcn@latest add input card badge
```
