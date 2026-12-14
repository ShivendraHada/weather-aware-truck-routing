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
pytest                                            # 40 unit tests

# frontend (http://localhost:5173, proxies /api to :8000; edit vite.config.ts if you changed the port)
cd frontend && npm install && npm run dev
```

Single-process production-style run: `cd frontend && npm run build`, then run Django;
it serves `frontend/dist` itself. Or `docker build -t wtr . && docker run -p 8000:8000 -e DJANGO_SECRET_KEY=x wtr`.

## Deploy

`render.yaml` + `Dockerfile` deploy the whole app as one web service (Render, Fly, Railway...).
Env: `DJANGO_SECRET_KEY` (required), `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, optional
`OSRM_BASE_URL`, `OPEN_METEO_URL`, `PHOTON_URL`.

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/plan/` | `{origin:{lat,lon}, destination:{lat,lon}, departure (ISO), load_weight_lb, interval_miles: 10\|25\|50}` -> 3 routes with checkpoints, risk, summaries, recommendation |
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

## Assumptions and limits

- Wind uses sustained `wind_speed_10m`, not gusts. Rain = `rain` mm/h, snow = `snowfall` cm/h of fresh snow, converted to in/hr.
- No hours-of-service breaks or traffic; ETA is driving time at truck-capped speeds.
- Forecast horizon is 15 days; later ETAs use the last available hour and are flagged.
- Long trips auto-raise the checkpoint spacing (10 -> 25 mi) to keep <=200 checkpoints per route.
- Public OSRM/Open-Meteo/Photon servers are fair-use; results are cached (routes 30 min, forecasts 20 min).
  For real traffic, self-host OSRM/Valhalla (truck profile) and set `OSRM_BASE_URL`.
