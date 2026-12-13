# AI Travel Planner — MVP Product Flow

**Status:** Product flow agreed; aligned with `TRIP_WIZARD_SPEC.md` (December 2026)  
**Product type:** AI-powered City Trip Planner  
**Repository:** `Maddie02/ai-travel-planner`  
**Related documents:** `TRIP_WIZARD_SPEC.md` (source of truth for wizard fields and validation), `AI_PLANNING_ARCHITECTURE.md` (API contract and planning logic)

## 1. Product Goal

AI Travel Planner helps users create a personalized, day-by-day itinerary for a **single city**, based on their travel dates, group, interests, and preferences. The generated plan combines real points of interest (POIs), AI-based recommendations, and practical route planning.

The MVP should demonstrate one complete journey: **enter preferences → generate a plan → explore daily schedules and routes on a map**.

## 2. MVP Boundaries

- **Destination:** one city per trip (no multi-city or country-level itinerary generation).
- **Duration:** 1–5 calendar days.
- **Access:** no account or sign-in required to generate a trip.
- **Output:** an itinerary organized by day, with a manageable number of relevant stops. Targets per full day depend on travel pace (relaxed ~2–3, balanced ~3–4, packed ~4–5 main attractions; see `TRIP_WIZARD_SPEC.md`), reduced for short days.
- **Planning inputs:** dates are required; approximate arrival and departure times are optional.
- **Time assumptions:** if times are not provided, use a clearly communicated default sightseeing window (09:00–19:00 local time); a user-supplied arrival or departure time restricts the respective day's available window (with buffers defined in `TRIP_WIZARD_SPEC.md`). These are planning assumptions, not confirmed transport details.
- **Data reliability:** only use POIs returned by the places provider. Opening hours come from community-sourced map data and are always shown as unverified; prices are never shown; travel times are labeled as estimates.
- **No starting location:** the MVP does not ask for accommodation. Each day's route starts at its first planned stop.

## 3. User Flow

### Screen 1 — Landing Page

- Explain the product in one sentence and show a primary **Start planning** call to action.
- Optionally accept a city in the hero search field.
- If a city is entered, carry it into the wizard; otherwise, start with an empty destination field.
- Do not require authentication.

### Screen 2 — Trip Preferences Wizard (4 steps)

**Step 1: Destination & Dates**
- Search and select a city via autocomplete (the selection must resolve to a real city, not just free text).
- Select start and end dates (1–5 calendar days, inclusive; start date not in the past).
- Optionally enter approximate arrival time on the first day and departure time on the last day.

**Step 2: Travelers**
- Select traveler type: Solo, Couple, Family, or Friends.
- Enter number of adults (fixed for Solo and Couple); for Family, optionally enter children and their ages.

**Step 3: Interests & Travel Style**
- Select one or more interests (e.g., Culture, History, Food, Nature, Shopping, Nightlife).
- Select travel pace: Relaxed, Balanced, or Packed.

**Step 4: Additional Preferences**
- Select budget category: Budget, Mid-range, or Premium.
- Select preferred transport: Walking, Public transport, or Driving.
- Optionally enter special requests in free text (max 500 characters).
- Review preferences and submit via **Generate my trip**.

**Wizard behavior:** Support Back/Next navigation and field validation. Keep the entered answers if the user goes back or generation fails.

### Screen 3 — Itinerary Generation

- The frontend submits the validated preferences to the backend.
- Show a clear loading state (generation can take up to ~30–60 seconds). Do not display invented progress percentages or imply that unavailable external data was checked.
- In case of failure, show **Try again** and **Edit preferences**, preserving the user's input.

**Backend generation flow:**
1. Validate preferences and resolve the selected city.
2. Fetch relevant attractions and restaurants from the places API (bounded candidate list).
3. Normalize and deduplicate candidates; retain provider IDs and coordinates.
4. Ask the LLM to choose and group suitable POIs into daily plans based on preferences and constraints.
5. Validate the LLM output: drop any place that is not in the candidate list (with a warning) and enforce the response schema.
6. Estimate travel times, order stops per day, and drop stops that do not fit the day's window (with a warning).
7. Return a structured itinerary to the frontend.

### Screen 4 — Generated Trip Itinerary

- Show a trip header with city, dates, number of days, travelers, and key preferences (taken from the wizard state on the frontend).
- Allow switching between **Day 1**, **Day 2**, etc.
- For each day, show a chronological timeline with suggested times, stop names, categories, short descriptions, and estimated visit durations.
- Show travel legs between stops (mode, approximate duration/distance), labeled as estimates.
- Show an interactive map with numbered markers matching the timeline and a route line when valid routing geometry exists.
- Provide an **Open in map** link for every stop (built from coordinates) and the place's website when available.
- Show opening hours as "unverified" when present and "unknown" when missing; never present them as confirmed facts.
- The itinerary is not persisted. Refreshing the page may lose it (accepted MVP limitation; the frontend may optionally keep the last result in `sessionStorage`).

## 4. AI Responsibilities and Limits

The LLM is responsible for **personalization and selection**, not for inventing locations or calculating navigation geometry.

- **LLM:** rank and choose suitable candidate POIs, group them by day, and provide short explanations.
- **Places API:** source of real place identifiers, categories, and coordinates.
- **Routing logic/API:** calculate travel legs, order visits, and check basic daily feasibility (time window only).
- **Backend validation:** enforce the itinerary schema, valid POI references, day count, and basic scheduling constraints.

A successful MVP should produce meaningfully different suggestions for different travel preferences in the same city.

## 5. Technology Direction

- **Frontend:** Next.js, TypeScript, Tailwind CSS, shadcn/ui, MapLibre.
- **Map tiles:** OpenFreeMap (free, no API key).
- **Backend:** Python, FastAPI, Pydantic.
- **AI:** Gemini Flash-Lite through an API (with provider-specific code isolated behind a service interface).
- **Places, city search, and routing:** Geoapify (free plan).
- **Persistence:** none for the MVP; revisit later if saving trips becomes part of the scope.
- **Cost:** the MVP runs entirely on free tiers with no credit card. Exceeding a daily limit makes requests fail temporarily; it does not create charges.

## 6. Out of Scope for the Initial MVP

- Multiple cities or cross-country travel planning.
- Flight, hotel, or restaurant booking integrations.
- Live hotel prices, ticket prices, or guaranteed total trip budgets.
- Accounts, authentication, and a persistent My Trips dashboard.
- Sharing links, PDF export, and collaboration.
- Full conversational AI editing of an itinerary.
- Accommodation / starting-point input and opening-hours-aware scheduling.

**Potential follow-ups:** regenerate a plan, swap a single stop, save a plan, hotel as daily start point, comparing LLM providers (DeepSeek, Qwen) on the same inputs.

## 7. MVP Demo Success Criteria

1. A user can select a real city, choose a 1–5-day date range, and complete the wizard.
2. The backend returns a schema-valid itinerary containing **real candidate POIs** and no invented place IDs.
3. The itinerary is displayed by day with sensible estimated times and stop details.
4. The map shows the corresponding stops, with routing information where supported.
5. Changes to traveler interests or pace produce visibly different recommendations in a documented, repeatable comparison scenario (same city and dates, two prepared preference sets, outputs saved for the demo).
6. Errors do not erase the user's preferences; the user can retry generation.

## 8. GitHub Issue Ownership and Workflow

The project has two primary owners:

- **Frontend (FE):** the teammate owns Next.js screens, wizard state/validation UI, loading/error states, itinerary timeline, map rendering, and API client integration.
- **Backend (BE):** the other developer owns FastAPI endpoints, city/POI discovery, external APIs, AI prompting and structured outputs, route planning, validation, and automated backend tests.

**Issue rules:**
- Create **separate FE and BE issues per feature** when both layers are involved. Avoid generic full-stack issues.
- Use titles such as `[FE] Build trip preferences wizard` and `[BE] Implement trip generation endpoint`.
- Link related issues with **Blocked by / Depends on** references.
- Maintain a shared API contract: BE proposes the OpenAPI/Pydantic schemas; FE reviews payloads and uses mocks until the endpoint is ready.
- Track work on one Kanban board: **Todo → In Progress → Done**, without sprints or milestones.
- Create detailed implementation issues only after the remaining behavior and API contracts are agreed upon.

## 9. Decision Log

All decisions needed before writing feature issues are now made:

| Topic | Decision | Where |
| --- | --- | --- |
| Required vs optional wizard fields | Defined per field | `TRIP_WIZARD_SPEC.md` |
| City autocomplete provider and canonical ID | Geoapify Geocoding Autocomplete (`type=city`); Geoapify `place_id` is the canonical city ID | `AI_PLANNING_ARCHITECTURE.md` |
| Request/response JSON and error contract | Defined; to be implemented as Pydantic models and exposed via OpenAPI | `AI_PLANNING_ARCHITECTURE.md` |
| Unsupported / failed transport mode | Fall back to straight-line estimate, labeled as approximate | `AI_PLANNING_ARCHITECTURE.md` |
| First/last-day buffers | 60 min after arrival, 90 min before departure | `TRIP_WIZARD_SPEC.md` |
| Meal breaks | Optional lunch stop, soft window 12:00–14:00 | `AI_PLANNING_ARCHITECTURE.md` |
| POIs with missing hours | Allowed; shown as "unknown". Opening hours are not enforced by the scheduler in the MVP | `AI_PLANNING_ARCHITECTURE.md` |
| Saving/editing itineraries for the demo | Out of scope | Section 6 |
