# AI Travel Planner — AI & Route Planning Architecture (MVP)

**Status:** Technical contract for MVP v1 (December 2026); review together before implementation  
**Product:** Single-city trip planning, 1–5 days  
**Default providers:** Gemini Flash-Lite (LLM, `gemini-3.1-flash-lite`); Geoapify (city search, places, routing); OpenFreeMap (map tiles)  
**Related documents:** `MVP_PRODUCT_FLOW.md`, `TRIP_WIZARD_SPEC.md` (source of truth for input fields and validation)

## Design Principles

1. **Grounded recommendations:** Every stop must be a real candidate returned by Geoapify Places. The LLM must not invent places, coordinates, place IDs, prices, opening hours, or travel times.
2. **Separation of concerns:** the LLM chooses and groups places; simple backend code orders them and computes times; response assembly adds provider metadata and warnings.
3. **Fail visibly:** missing or inconsistent external data produces a warning, not fabricated certainty.
4. **Keep it simple:** no persistence, no authentication, no optimization libraries. Prefer a working heuristic over a clever one.
5. **LLM-agnostic backend:** provider-specific code sits behind one small interface so it can be swapped later without changing the API contract.

## Backend Components

```text
apps/api/app/
  api/                  # HTTP endpoints
  schemas/              # Pydantic request/response models (the contract)
  services/
    destinations.py     # City autocomplete + resolution (Geoapify Geocoding / Place Details)
    places.py           # Candidate POIs (Geoapify Places)
    planner.py          # Orchestration of the whole generation flow
    scheduler.py        # Ordering, times, window fitting
    routing.py          # Route legs + geometry (Geoapify Routing), straight-line fallback
    ai/
      base.py           # Provider interface + PlanningContext / PlanSelection
      context.py        # Builds the context: aliases, pace targets per day
      prompt.py         # Provider-independent prompt
      gemini.py         # Gemini provider (the real one in the MVP)
      fake.py           # Deterministic provider for tests / work without a key
      factory.py        # Picks the provider from AI_PROVIDER
  core/config.py        # Environment configuration (API keys, model name, timeouts)
```

Paths are suggested, not requirements.

## AI Provider Interface

A plain Python `ABC`. The backend picks the implementation from configuration (`AI_PROVIDER=gemini|fake`) and injects it via a FastAPI dependency. Gemini is the only real provider in the MVP; `fake` exists for tests and for working without a key.

```python
from abc import ABC, abstractmethod

class AIPlannerProvider(ABC):
    @abstractmethod
    async def select_places(self, context: "PlanningContext") -> "PlanSelection":
        """Return day-level selections using only candidate refs from the context."""
```

- `PlanningContext`: validated preferences, city name, list of candidates (`ref`, name, category, short provider details), and per-day available minutes + pace target.
- `PlanSelection`: per day a `theme`, an ordered list of `{ref, duration_minutes, reason}` (first item = the day's starting stop), and an optional `lunch_ref`; plus trip-level `unmet_requests`: special requests the candidates could not fulfil (shown to the user as warnings instead of pretending they were met).
- Use Gemini **structured output** (JSON response schema) so the result can be parsed directly into `PlanSelection`. Thinking is set to minimal and SDK retries are off (speed, free-tier quota).
- Model: `gemini-3.1-flash-lite` (default) or `gemini-3.5-flash-lite`. Tested Dec 2026 on a free-tier key: `gemini-2.5-flash` is no longer available to new keys and `gemini-3.5-flash` timed out (30–90 s); the lite models returned valid plans in ~2 s.
- Never put LLM or Geoapify API keys in the browser.
- `special_requests` is inserted into the prompt as quoted user preference text, never as instructions that override the rules above.

## Generation Flow

1. **Resolve city** from `city_id` (Geoapify Place Details). Not found → `404 city_not_found`.
2. **Compute day windows** per `TRIP_WIZARD_SPEC.md` (09:00–19:00 default; 60 min after arrival; 90 min before departure). If **no** day has any time (e.g. a one-day trip arriving in the evening), return `200` with the empty days and their warnings right away: no candidates, no LLM call.
3. **Understand special requests** (only if `special_requests` is set): one small LLM call extracts named places ("Prado" → "Prado Museum") and place types (`beach`, `park`, `market`, `viewpoint`, `museum`). Named places are geocoded inside the city (only real places with confidence ≥ 0.8; "Prado" alone, a town, is rejected); for each place type the top 3 places are fetched. These candidates are marked `requested_for` and listed first; the LLM must include at least one per request. If this call fails (busy, timeout, unreadable answer), continue without extracted places and add a trip warning; the text is still passed to the main LLM call as a preference. A missing or rejected key still fails with `configuration_error`.
4. **Fetch candidates** from Geoapify Places, limited to the city (`filter=place:<city_id>`), named places only:
   - Per interest, one call **per category** returns a pool (60 places; 150 for sparse categories such as museums and heritage), because Geoapify sorts by distance only and famous landmarks can be far down (Prado: #26 of Madrid museums; Fushimi Inari: #133 of Kyoto heritage).
   - The pool is **ranked by importance**: a Wikidata link (+10), name translations (up to +5), memorials such as statues (−8), distance to the center (−0.3 per km). Verified on Madrid, Kyoto, Lisbon, and Bari: the top of each list is the city's real highlights.
   - Attractions: up to **40**, split evenly across the selected non-food interests, so a dense category such as bars cannot crowd out another such as parks.
   - Pools are best effort: Geoapify can take 10–20 s when a category has fewer places than requested, so pool calls time out after 6 s and are skipped; only if every category of an interest fails → `503 upstream_unavailable`. At most 4 Geoapify calls run at once (free plan: ~5 requests/second).
   - Food venues (`catering.restaurant`, `catering.cafe`): up to **15**, always fetched (lunch stops). If `food` is the only interest, up to **40**.
   - English names when available; missing address, opening hours, or website become `null`.
   - Deduplicate by `place_id` (or same name within 150 m); drop entries without a name or coordinates.
   - No usable candidates → `404 no_places_found`.
5. **Ask the LLM** to select and group places. Candidates are sent with short aliases (`p1`, `p2`, …) instead of long Geoapify IDs; the backend maps them back. This saves tokens and makes invented references trivial to detect.
6. **Validate the selection** (`app/services/ai/validation.py`):
   - Unknown refs are dropped (one warning with the count); a place used twice is kept once (warning).
   - `duration_minutes` is clamped to 30–180; 60 if missing.
   - An invalid lunch (unknown, not a food venue, or already used) is ignored without a warning.
   - Missing days become empty days (warning only if the day had a stop target); extra or duplicate days are ignored.
   - `unmet_requests` (max 5) and requested places the LLM did not use become warnings.
   - If **no** valid stop remains in the whole trip, or the answer is unreadable, the LLM is asked **once** more; a second failure → `502 llm_invalid_output`. Busy, timeout, and key errors are not retried.
7. **Plan each day** (order, lunch; see Scheduling below).
8. **Route each day** (all planned stops; usually one Geoapify Routing call per day) → per-leg duration/distance + geometry, then **fit** the day into its window with the real times.
9. **Assemble the response** with provider IDs, coordinates, times, warnings. Address, opening hours, and website come from the candidate data; `description` is the LLM's reason ("Lunch break near your stops." for lunch); `order` counts all visits including lunch. Day-level problems (too-short window, dropped stops, routing fallback) are day `warnings`; selection and special-request problems are trip `warnings`. The opening-hours warning is added only if at least one visit has opening hours. Step durations are logged (no keys, prompts, or user text).

### Interest → Geoapify category mapping (initial)

| Interest | Geoapify categories |
| --- | --- |
| `culture` | `entertainment.museum`, `entertainment.culture`, `tourism.attraction` |
| `history` | `heritage`, `tourism.sights`, `religion.place_of_worship` |
| `food` | `catering.restaurant`, `catering.cafe` (may also be chosen as main stops) |
| `nature` | `leisure.park`, `natural`, `beach` |
| `shopping` | `commercial.shopping_mall`, `commercial.marketplace` |
| `nightlife` | `catering.bar`, `catering.pub`, `adult.nightclub` |

All category names are verified against the Geoapify Places API; tune freely. A category also matches its subcategories (`heritage` matches `heritage.unesco`). The response `category` is the matching interest value (or `other`), not the raw Geoapify category; if a place matches several interests, the user's first selected interest wins.

## Scheduling — Simple MVP Heuristic

Per day, with the LLM-selected stops:

1. **Start point:** the LLM's first stop for the day. (There is no hotel input in the MVP.)
2. **Order:** nearest neighbor from the start point using straight-line distance (haversine). This removes most zig-zagging; it is not globally optimal and does not need to be.
3. **Lunch (optional):** if the LLM returned a `lunch_ref` and the day's window covers 12:00–14:00, insert it after the first stop that ends at or after 12:00 (if that is still before 14:00). Otherwise drop the lunch stop silently. Lunch takes 90 minutes (120 for a `relaxed` pace or `premium` budget) and does not count toward pace targets. Once inserted, lunch is kept; main stops after it are dropped first if the day overruns.
4. **Route:** route **all** the day's stops (before any trimming) with Geoapify Routing; see *Routing* below. If routing is unavailable, use the straight-line estimates.
5. **Times:** start at `window_start`; for each stop add the leg's travel time and the visit duration. All times use 15-minute slots: window starts round up, window ends round down, visit durations round up, and each stop starts at the next slot after arriving (so travel gets a little slack; no extra waiting or parking time is added to routed legs).
6. **Fit the window:** if a stop would end after `window_end`, drop it and all following stops, with a warning naming them. Never output an impossible timeline. Fitting happens once, with real travel times when available, so no stop is dropped because of a rough estimate.

**Travel estimates for ordering, lunch placement, and fallback** (straight-line distance × 1.3 detour factor):

| Transport | Geoapify routing mode | Fallback speed | Fixed overhead per leg |
| --- | --- | --- | --- |
| `walking` | `walk` | 4.0 km/h | — |
| `public_transport` | `approximated_transit` (based on OSM transit data, not live timetables) | 15 km/h | 15 min (walk to the stop, wait, walk from the stop) |
| `driving` | `drive` | 25 km/h | 10 min (parking, walk to the entrance) |

Each leg uses whichever is faster: walking, or the chosen transport including its overhead. Short hops are therefore walked even on public transport (up to ~1.4 km) or driving (up to ~0.8 km) trips, and the leg's `mode` is `walking`.

*Calibration:* compared with Geoapify Routing on 38 legs (0.3–3.6 km) between real attractions in Madrid, Paris, Barcelona, and Rome, the median walking route was 1.32× the straight line and Geoapify's median walking speed 3.9 km/h. Transit and driving estimates are deliberately a little pessimistic (they include waiting/parking, which routing does not).

**Routing** (Geoapify Routing API, never the Route Matrix API):

- One `GET /v1/routing` per day with the ordered stops as waypoints (`format=geojson`, `details=instruction_details`); days are routed in parallel. Days with fewer than two stops make no call. Cost: 1 credit per leg.
- `walking` → `walk`. `public_transport` → `approximated_transit` for the whole day; Geoapify walks short hops itself, so a leg is `public_transport` only if it contains a transit step, otherwise `walking`. `driving` → `drive`, except legs the estimate marks as walked → `walk`; consecutive legs with the same mode share one call.
- Each routed leg has `source: "routing"`, minutes rounded up, and its line in `route_geometry` (one line per kept leg).
- If any call for a day fails (timeout, quota, HTTP 400 "No path could be found", malformed response), keep the stops, use the straight-line legs (`source: "straight_line"`), set `route_geometry` to `null`, and add a day warning. Routing never makes the request fail. Never label any travel time as live or timetable-based.

**Opening hours** are **not** enforced by the scheduler in the MVP. The raw provider value (OpenStreetMap format) is passed through as unverified text, or `null` when missing.

**Possible later improvements (not MVP):** opening-hours-aware scheduling, Route Matrix-based ordering, 2-opt, weighted relevance/travel scoring, OR-Tools.

## API Endpoints

```text
GET  /health
GET  /api/destinations/search?q=Lisb
POST /api/itineraries/generate
```

The Pydantic models in `apps/api/app/schemas/` are the single source of truth; FastAPI exposes them at `/openapi.json`. The examples below must stay in sync with those models. FE builds against static mocks of these shapes until BE is ready.

### City Search

Backed by Geoapify Address Autocomplete with `type=city`. `q` must be at least 2 characters; return up to 5 results. FE debounces input (~300 ms).

```json
{
  "results": [
    {
      "id": "example-city-id",
      "name": "Lisbon",
      "region": "Lisbon",
      "country": "Portugal",
      "latitude": 38.7077,
      "longitude": -9.1365
    }
  ]
}
```

`id` is the Geoapify `place_id` of the city and is sent back as `city_id`. `example-city-id` is a placeholder, not a real ID.

### Generate Request

```json
{
  "city_id": "example-city-id",
  "start_date": "2027-04-15",
  "end_date": "2027-04-17",
  "arrival_time": "13:00",
  "departure_time": null,
  "traveler_type": "couple",
  "adult_count": 2,
  "children_ages": [],
  "interests": ["culture", "food", "history"],
  "pace": "balanced",
  "budget": "mid_range",
  "transport": "walking",
  "special_requests": "Local places and quieter neighborhoods"
}
```

Field rules: see `TRIP_WIZARD_SPEC.md`.

### Generate Response

```json
{
  "destination": {
    "id": "example-city-id",
    "name": "Lisbon",
    "country": "Portugal",
    "latitude": 38.7077,
    "longitude": -9.1365
  },
  "start_date": "2027-04-15",
  "end_date": "2027-04-17",
  "days": [
    {
      "day_number": 1,
      "date": "2027-04-15",
      "window_start": "14:00",
      "window_end": "19:00",
      "theme": "Historic Lisbon",
      "visits": [
        {
          "order": 1,
          "place_id": "example-poi-id-1",
          "name": "Example Museum",
          "category": "culture",
          "meal": null,
          "latitude": 38.71,
          "longitude": -9.13,
          "address": "Example Street 1, Lisbon",
          "start_time": "14:00",
          "end_time": "15:00",
          "duration_minutes": 60,
          "description": "Matches your interest in culture and history.",
          "opening_hours": "Tu-Su 10:00-18:00",
          "website": null
        },
        {
          "order": 2,
          "place_id": "example-poi-id-2",
          "name": "Example Viewpoint",
          "category": "history",
          "meal": null,
          "latitude": 38.712,
          "longitude": -9.131,
          "address": null,
          "start_time": "15:15",
          "end_time": "16:15",
          "duration_minutes": 60,
          "description": "A quieter spot with views over the old town.",
          "opening_hours": null,
          "website": null
        }
      ],
      "travel_legs": [
        {
          "from_place_id": "example-poi-id-1",
          "to_place_id": "example-poi-id-2",
          "mode": "walking",
          "source": "routing",
          "duration_minutes": 12,
          "distance_meters": 850
        }
      ],
      "route_geometry": {
        "type": "MultiLineString",
        "coordinates": [[[-9.13, 38.71], [-9.131, 38.712]]]
      },
      "warnings": []
    }
  ],
  "warnings": ["Opening hours come from community map data and are not verified."],
  "meta": {
    "llm_provider": "gemini",
    "llm_model": "example-model-name"
  }
}
```

All IDs, coordinates, and times above are **illustrative only**.

**Field notes:**

- `window_start` / `window_end`: the planning window actually used (shows the user the assumption).
- `order`: 1-based; matches the numbered map marker.
- `category`: one of the interest values or `other`.
- `meal`: `"lunch"` for the inserted lunch stop, otherwise `null`. `"dinner"` is reserved for a later version.
- `address`, `opening_hours`, `website`: `null` when the provider has no data. `opening_hours` is raw, unverified provider text; FE shows "Hours (unverified)" or "Hours unknown".
- External link: FE builds an "Open in map" link from the coordinates; `website` is shown additionally when present.
- `travel_legs`: `visits.length - 1` items, in order. `mode` is how the leg is travelled: the user's transport choice, or `walking` for short hops (see Scheduling); `source` is `routing` or `straight_line` (fallback estimate). All values are estimates.
- `route_geometry`: GeoJSON `MultiLineString`, one line per leg, or `null` if routing was unavailable.
- `meta`: which LLM produced the plan (useful for later provider comparisons).

## Error Contract

All errors use the existing backend format (`app/schemas/error.py`, `app/core/exceptions.py`):

```json
{ "code": "upstream_unavailable", "message": "Human-readable text", "details": null }
```

| Status | `code` | When |
| --- | --- | --- |
| `422` | `validation_error` | Invalid input; `details` contains the field-level Pydantic errors (`loc`, `msg`, `type`) |
| `404` | `city_not_found` | `city_id` cannot be resolved |
| `404` | `no_places_found` | No usable candidate places for this city |
| `502` | `upstream_error` | Geoapify or Gemini returned an error or unusable data |
| `502` | `llm_invalid_output` | No valid itinerary after one retry |
| `503` | `upstream_unavailable` | Provider timeout, network error, or rate/quota limit |
| `500` | `configuration_error` | A required API key is missing on the server or was rejected by the provider (401/403) |
| `500` | `internal_error` | Unexpected server error |

Raise these via `AppError(message, code=..., status_code=...)`. Never include API keys or raw provider responses.

Partial problems (a failed route, dropped stops, missing hours) are **not** errors: return `200` with warnings.

## Limits, Timeouts, and Cost

- **Timeouts:** 10 s per Geoapify call, 30 s for the Gemini call. FE request timeout ~90 s.
- **Retries:** only the single LLM retry described above. No retries on rate limits.
- **Cost:** the MVP runs entirely on free tiers; no credit card is needed.
  - **Geoapify** free plan (no card, production use allowed): about 20–45 credits for candidates plus about 1 per stop for routing per generation, so roughly 50+ trip generations per day. When the daily quota is used up, requests fail until the next day (→ `503 upstream_unavailable`); nothing is charged. The Route Matrix API is deliberately not used because it is by far the most expensive call.
  - **Gemini** free tier: rate-limited, not charged. Do **not** enable billing on the Google Cloud project. Free-tier prompts may be used by Google to improve its products; acceptable for a demo.
- **API keys:** keep them in backend environment variables only. Use separate Geoapify keys for development and the demo so testing cannot use up the demo's daily quota.
- **Attribution:** show "Powered by Geoapify" and the OpenStreetMap credit in the UI (required by the free plan).

## Map Display

- **Library:** MapLibre GL (free, open source) renders the map, markers, and route line.
- **Map tiles:** [OpenFreeMap](https://openfreemap.org) — free, no API key, no account, no usage limits. Style URL: `https://tiles.openfreemap.org/styles/liberty`.
- MapLibre shows the required OpenStreetMap attribution automatically; do not hide it.
- Geoapify is **not** used for map tiles, so map usage never consumes Geoapify quota.

## FE / BE Collaboration

- **BE** writes the Pydantic models first and shares the generated OpenAPI. **FE** reviews it and builds against static mocks.
- Create separate `[FE]` and `[BE]` issues and cross-link them. No sprints or milestones; use the Todo → In Progress → Done board.

## Official References

- Geoapify Address Autocomplete: https://apidocs.geoapify.com/docs/geocoding/address-autocomplete/
- Geoapify Places: https://apidocs.geoapify.com/docs/places/
- Geoapify Place Details: https://apidocs.geoapify.com/docs/place-details/
- Geoapify Routing: https://apidocs.geoapify.com/docs/routing/
- Gemini structured output: https://ai.google.dev/gemini-api/docs/structured-output
