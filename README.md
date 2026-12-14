# Weather-Aware Truck Routing

React + Django app that gives a truck driver three route options, samples weather at the
truck's **estimated arrival time** at each checkpoint, classifies risk using the provided
wind/rain/snow + load rules, and recommends the safest route. A map shows every route,
checkpoint, ETA and risk level, plus a weather-risk heatmap with a 0-48 h forecast slider.

All third-party APIs are keyless: **OSRM** (routing), **Open-Meteo** (hourly forecast),
**Photon/OSM** (place search), Esri street map tiles (override via `VITE_TILE_URL`).

## Run locally

```bash
# backend (http://localhost:8000)
cd backend && python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
DJANGO_DEBUG=1 python manage.py runserver        # pick another port if 8000 is taken
pytest                                            # 160 tests, no network needed

# frontend (http://localhost:5173, proxies /api to :8000; edit vite.config.ts if you changed the port)
cd frontend && npm install && npm run dev
npm test                                          # 23 frontend tests (vitest)
```

Single-process production-style run: `cd frontend && npm run build`, then run Django;
it serves `frontend/dist` itself. Or `docker build -t wtr . && docker run -p 8000:8000 -e DJANGO_SECRET_KEY=x wtr`.

## Deploy

`render.yaml` + `Dockerfile` deploy the whole app as one web service (Render, Fly, Railway...).
Env: `DJANGO_SECRET_KEY` (required), `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, optional
`OSRM_BASE_URL`, `OPEN_METEO_URL`, `PHOTON_URL`, and `OPEN_METEO_API_KEY`.

**Weather providers.** `WEATHER_PROVIDER=auto` (default) uses Open-Meteo and, when it throttles the host (shared hosting IPs often
get HTTP 429), switches automatically to **MET Norway** for 5 minutes (also keyless; one request per point, rain/snow split derived from
temperature and symbol, 10:1 snow ratio). Force one with `WEATHER_PROVIDER=open-meteo|met`. The response says which was used (`weather_source`).

**Weather quota.** The free Open-Meteo tier is limited per IP (600/min, 5,000/h) and hosting platforms share outbound IPs, so the
server snaps locations to a 0.05 deg grid, caches forecasts 30 min, retries 429s for ~30 s and then returns a clear HTTP 503.
For reliable demos set `OPEN_METEO_API_KEY` (paid plan); the server then switches to the commercial endpoint automatically.

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/plan/` | `{origin:{lat,lon}, destination:{lat,lon}, departure (ISO), load_weight_lb, interval_miles: 10\|25\|50, include_breaks?: bool, use_gusts?: bool}` -> 3 routes with checkpoints, risk, summaries, recommendation |
| `POST /api/heatmap/` | same body -> sampled corridor points with 49 hourly values (hour 0 = departure hour) |
| `GET /api/geocode/?q=` | place suggestions |

## How it works

- `routing/osrm.py` - OSRM alternatives; if fewer than 3 distinct routes come back, extra routes are
  built through sideways "via" waypoints and kept only if they are genuinely different (<=80% overlap)
  and not >1.6x slower. Step speeds are capped at 62 mph (OSRM is a car profile).
- `routing/planner.py` - checkpoints at 0, every N miles, and the destination. ETA comes from cumulative
  step durations; forecast is linearly interpolated to that ETA. Each checkpoint owns the road
  midpoint-to-midpoint, so "miles at a risk level" is exact and sums to the route length.
- `routing/risk.py` - threshold + load rules (pure functions, fully tested). Boundary choices are documented at the top of the file.
- **Recommendation**, lexicographic: No Travel miles -> Severe miles -> High miles -> mile-weighted
  average risk (0-4) -> duration. No Travel miles rank first because that route can't be driven.
  The response includes a plain-English reason naming the deciding criterion.
- **Heatmap**: server samples points along and across all routes; the client does a Gaussian-kernel
  *average* of risk (not additive density, so many low-risk points never look dangerous) on a low-res
  canvas. Moving the slider only re-splats ~300 points, no network calls.

## Options

- **Include required rest breaks** (`include_breaks`): adds a 30-minute break after 8 h of driving and a 10-hour rest after 11 h
  (simplified FMCSA rules, `routing/hos.py`) so ETAs, and therefore the forecast hour sampled, reflect a legal driver.
- **Rate wind by gusts** (`use_gusts`): classify wind using `max(sustained, gust)` instead of sustained speed.

## Testing

`backend/tests` (160 tests) never touch the network: OSRM and Open-Meteo are mocked, and `conftest.py` builds synthetic roads
and forced storms. They cover the risk thresholds and load rules at every boundary, ETA-based sampling (the same storm hits
a fast truck but not a slow one), recommendation order (No Travel > Severe > High > average risk > time) including cases
where the fastest route loses, HOS, gusts, route generation and the via-waypoint fallback, provider retry/caching/error
handling, API validation, error mapping and the SPA fallback. `frontend` has vitest tests for the kernel risk surface,
formatters, API client and the main components.

## Assumptions and limits

- Rain = `rain` mm/h, snow = `snowfall` cm/h of fresh snow, converted to in/hr. Wind is sustained speed unless gust mode is on.
- No live traffic, fuel stops or loading time. ETAs are driving time at truck-capped speeds (plus breaks if enabled).
- Forecast horizon is 15 days; later ETAs use the last available hour and are flagged.
- Spacing is raised from 10 to 25 miles only for trips over ~2,600 miles (to keep <=260 checkpoints per route); the UI says so.
- Extra routes built through via-waypoints must be <=1.4x the fastest route's time and <=1.35x the shortest distance.
- Public OSRM/Open-Meteo/Photon servers are fair-use; results are cached (routes 30 min, forecasts 20 min). Place search falls
  back from Photon to Open-Meteo's geocoder. For real traffic, self-host OSRM/Valhalla (truck profile) and set `OSRM_BASE_URL`.
- Free hosting sleeps when idle: the first request after a break can take up to a minute (the UI explains this while loading).
- Basemap tiles are Esri's keyless street map (openstreetmap.org blocks shared hosting domains); override with `VITE_TILE_URL`.
