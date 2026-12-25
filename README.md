# RapidAid

An emergency dispatch platform that decides which ambulance goes to which patient, and
to which hospital, when emergencies outnumber both.

**Simulated data only. In a real emergency, phone your local emergency number.**

## Status

Phase 1 of 5 is complete. A caller sends an SOS, the system picks a unit and holds a bed, and
the driver takes the patient to hospital, all through the screens. Live maps, breakdowns and
the control room come in phase 2.

| Works now | How |
|---|---|
| The right unit, not just the nearest | Severity, road time, equipment and area coverage |
| No double booking | Row locks, checked by 100 simultaneous requests for 20 units |
| Silent drivers | An offer moves on after 30 seconds |
| Beds | Held on dispatch, returned on cancel, found later if all are full |
| Explained choices | Every booking records why its unit was chosen |

## Run it

You need Docker Desktop and nothing else.

```
docker compose up --build
```

Then open http://localhost:5173. API docs are at http://localhost:8000/docs.

If a port is already in use, set `WEB_PORT`, `API_PORT`, `DB_PORT` or `REDIS_PORT` in a
`.env` file. Stop with `docker compose down`; add `--volumes` to erase the database too.

To see a trip, open two browsers (or one normal and one private window). Sign in as
`driver3@example.com` and press **Go online**, then sign in as `caller@example.com` and send
an SOS.

The first start adds an invented city with 20 ambulances and 4 hospitals. Sign in as
`caller`, `driver1` to `driver20`, `hospital`, `dispatcher` or `admin`, each followed by
`@example.com`. The local password is `local-only-password`; set `SEED_PASSWORD` before the
first start to change it.

## Check it

Backend, with [uv](https://docs.astral.sh/uv/) and Docker running, from `backend`:

```
uv run ruff check .
uv run mypy app tests
uv run pytest
```

The web app's types come from the API. After changing a route, run
`uv run python -m app.openapi` here, then `npm run types` in `frontend`.

Frontend, with Node 24 or in the running container (`docker compose exec web ...`), from
`frontend`: `npm ci`, `npm run lint`, `npm test`, `npm run build`.

Whole system, while it is running, from `e2e`: `npm ci`,
`npx playwright install chromium`, `npm test`. These tests add accounts to the demo city.

Road times are estimated unless `OSRM_URL` in `.env` points to an
[OSRM](https://project-osrm.org) server.

## Folders

| Folder | Holds |
|---|---|
| `backend` | FastAPI application and tests |
| `frontend` | React web app |
| `e2e` | Browser tests of whole trips |
| `simulator` | City simulator (phase 4) |
| `load-tests` | k6 scripts (phase 4) |
| `infra` | Terraform for the live demo (phase 4) |
| `docs/decisions` | Why the system is built this way |
| `docs/screens` | Screen sketches: open `index.html` in a browser |
| `docs/engineering-log.md` | Bugs, causes and fixes |
