# AI Travel Planner — Trip Wizard Specification

**Status:** MVP v1 decision record (December 2026)  
**Scope:** Single-city itineraries, 1–5 calendar days  
**Related documents:** `MVP_PRODUCT_FLOW.md`, `AI_PLANNING_ARCHITECTURE.md`  
**Precedence:** this document holds the latest decisions; if another document conflicts with it, this one wins.

## Goal

Collect enough information to create a personalized, realistic city itinerary without requiring an account. The frontend owns the four-step wizard and its state; the backend owns authoritative request validation and city resolution.

## Step 1 — Destination & Dates

| Field | Type | Required | Rules / default |
| --- | --- | --- | --- |
| City | Autocomplete selection | Yes | Select a **city** from results returned by `GET /api/destinations/search`; send its canonical identifier (`city_id`), not arbitrary free text. |
| Start date | Local date (`YYYY-MM-DD`) | Yes | Calendar day in the destination. Must not be in the past. |
| End date | Local date (`YYYY-MM-DD`) | Yes | Inclusive duration must be **1–5 days**; end date cannot precede start date. |
| Arrival time | Local time (`HH:mm`) | No | Applies only to the first day; restricts sightseeing availability. |
| Departure time | Local time (`HH:mm`) | No | Applies only to the final day; restricts sightseeing availability. |

**"Not in the past":** the frontend checks against the browser's local date; the backend accepts `start_date >= today (UTC) - 1 day`. The one-day tolerance avoids needing the destination's timezone while never blocking a valid trip.

**Planning windows:** Default sightseeing hours are **09:00–19:00 local time** when times are not provided. For arrival/departure days, apply buffers (60 minutes after arrival; 90 minutes before departure), clipped to the normal daily window. If the remaining window is shorter than 60 minutes, return the day with no stops and a clear warning rather than invented stops. For a one-day trip, arrival and departure restrictions both apply; departure must be later than arrival.

## Step 2 — Travelers

| Field | Type | Required | Rules / default |
| --- | --- | --- | --- |
| Traveler type | `solo`, `couple`, `family`, `friends` | Yes | Single selection. UI labels: Solo, Couple, Family, Friends. |
| Adult count | Integer | Yes | `solo`: exactly 1 (not editable). `couple`: exactly 2 (not editable). `family`: 1–10, default 2. `friends`: 2–10, default 2. |
| Children | List of ages | No | Only shown and accepted for `family`; integer ages 0–17, max 10 children. Must be empty for other types. |

The selected group informs suitability, pacing, and recommendations; the application does not promise child-specific accessibility or availability verification.

## Step 3 — Interests & Travel Style

| Field | Type | Required | Rules / default |
| --- | --- | --- | --- |
| Interests | Multiple enum values | Yes | Select at least 1 from `culture`, `history`, `food`, `nature`, `shopping`, `nightlife` (extendable). |
| Travel pace | `relaxed`, `balanced`, `packed` | Yes | Default: `balanced`. |

**Scheduling targets (not quotas):** `relaxed` ~2–3 main attractions per full day; `balanced` ~3–4; `packed` ~4–5. Short days and long visits reduce the total. The optional lunch stop is not counted toward these targets; it is a suggestion, not a reservation.

## Step 4 — Additional Preferences

| Field | Type | Required | Rules / default |
| --- | --- | --- | --- |
| Budget | `budget`, `mid_range`, `premium` | Yes | Default: `mid_range`. A preference, **not** a verified total-cost estimate. |
| Transport | `walking`, `public_transport`, `driving` | Yes | Default: `walking`. UI labels: Walking, Public transport, Driving. |
| Special requests | Free text | No | Up to 500 characters; treat as preferences, not instructions overriding safety or verified place data. |

Final action: **Generate my trip**.

## Frontend Behavior

- Step navigation: **Back** and **Next**; validate the current step before moving forward.
- Preserve fields while moving between steps and if generation fails.
- Display field-level validation errors and a summary if submission fails.
- Pre-fill the city if the user selected it on the landing page, but require a valid selected autocomplete result.
- While generating, disable duplicate submissions and show a useful loading state; do not invent progress percentages.
- On error: **Try again** and **Edit preferences**, without wiping data.
- Use mock responses defined in the shared API contract before backend implementation is ready.

## Backend Validation

- Reject invalid city identifiers (`404`) and date ranges outside 1–5 inclusive calendar days or starting in the past (`422`).
- Validate `HH:mm` local times; check arrival/departure order on a one-day trip.
- Validate enum values, adult count per traveler type, children only for `family`, at least one interest, and special-request length.
- Return field-level HTTP 422 `validation_error` responses for invalid input (see error contract in `AI_PLANNING_ARCHITECTURE.md`); do not expose API credentials.

## Out of Scope

Flights, hotel reservations, exact ticket/meal prices, multi-city trips, authentication, saved-trip dashboard, and fully interactive AI chat.

## Ownership

**FE:** Screens, wizard interactions, client-side validation, responsive layout, form state, API client.  
**BE:** City search, Pydantic request validation, normalized city metadata, planning windows, generation endpoint.

## Implementation Preparation

Before implementation, both developers should review and agree on the request/response JSON in `AI_PLANNING_ARCHITECTURE.md`. FE can then build against mock responses while BE implements the endpoint.
