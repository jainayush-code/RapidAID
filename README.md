# RapidAid

An emergency dispatch platform that decides which ambulance goes to which patient, and
to which hospital, when emergencies outnumber both.

**Simulated data only. In a real emergency, phone your local emergency number.**

**[Try the live demo](https://43-204-76-214.sslip.io)**: press "See the control room". No account
needed. It runs on one small server, so please be patient if several people visit at once.

![The control room during a major accident: a queue of cases, moving ambulances on a map, and the reasons for the chosen unit](docs/images/control-room.png)

## Results

Each number has a script that reproduces it.

One busy minute with 50 calls for help and 500 position reports every second, before and after
tuning, on the same 4-processor machine:

| In one busy minute | Target | Before | After |
|---|---|---|---|
| Calls for help saved, 95% within | 200 ms | 77 ms | **26 ms** |
| First ambulance offered, 95% within | 2 s | 64.8 s | **356 ms** |
| Age of the live map, 95% below | 2 s | 1.9 s | **1.7 s** |
| Patients offered an ambulance | all | 2,565 of 3,000 | **3,001 of 3,001** |
| Position reports handled per second | 500 | 496 | **497** |
| Double bookings | 0 | 0 | **0** |

The worst problem was one query that could not use its index. [How it was found and
fixed](load-tests/README.md)


- **Right equipment for the worst cases:** 50% of P1 patients are reached by an advanced
  ambulance within 15 minutes, against 22% when the nearest one is sent. Over 7,338 invented
  incidents. [All results, assumptions and limits](simulator/README.md)
- **P1 patients reached sooner:** 90% within 19.5 minutes instead of 23.2, by calling a unit back
  from a minor case when that saves at least 5 minutes. Minor cases wait 25 seconds longer.
- **Fewer serious calls missed:** reading the caller's note, in English and Hindi, cuts missed serious
  calls from 48 to 2 of 57. When danger is described indirectly it still misses 19 of 20.
  [How this was measured, and why it flatters](docs/triage.md)
- **Shorter waits after a major accident:** matching the whole queue at once cuts the average by
  4%. On an ordinary day it changes nothing.
- **Any single part may fail:** six drills stop each one during a trip, on every push.

## What it does

| | How |
|---|---|
| The right unit, not just the nearest | Severity, road time, equipment and area coverage |
| No double booking | Row locks, checked by 100 simultaneous requests for 20 units |
| Second opinion | Danger signs in the note raise the severity, and never lower it. A language model can be added |
| Duplicate reports | Suggested by place, time and words. A dispatcher decides, and the caller can undo it |
| Diversion | A P1 may call back a unit from a minor case, under strict rules |
| Surge mode | The whole queue is matched together, one urgency level at a time |
| Live map and arrival times | A separate gateway sends one shared picture a second |
| Breakdowns | The patient is queued again with the same bed; help goes to where they are |
| Notifications, once each | Events saved with the change, sent through Kafka, repeats ignored |
| Response-time reports | A separate copy that can be deleted and rebuilt from the events |
| Strategy comparison | The same invented day, played once per strategy |
| Traces, dashboards and alerts | OpenTelemetry, Prometheus, Tempo and Grafana (optional add-on) |

```
Web app --HTTPS--> API ---------> PostgreSQL <--- Dispatcher (one active)
   |                |              ^      |
   |                +--> Redis     |      +--outbox--> Relay --> Kafka --+--> Notifications
   +--WebSocket--> Tracking -------+                                     +--> Analytics
```

On the live server, new requests for help have an API process of their own, so a busy fleet
cannot hold them up.

## Run it

You need Docker Desktop with about 3 GB of memory, and nothing else.

```
docker compose up --build
```

Then open http://localhost:5173. API docs are at http://localhost:8000/docs.

If a port is already in use, set `WEB_PORT`, `API_PORT`, `DB_PORT` or `REDIS_PORT` in a
`.env` file. Stop with `docker compose down`; add `--volumes` to erase the database too.

To see a city that moves by itself, add the demo and cause an accident:

```
docker compose --profile demo up --build
docker compose exec demo python -m app.demo accident
```

To take part in a trip yourself, open two browsers (or one normal and one private window). Sign in as
`driver3@example.com` and press **Go online**, then sign in as `caller@example.com` and send
an SOS. A third window signed in as `dispatcher@example.com` shows the control room. To see a
recovery, press **Report a breakdown** as the driver while `driver6@example.com` is online.

The first start adds an invented city with 20 ambulances and 4 hospitals. Sign in as
`caller`, `driver1` to `driver20`, `hospital` to `hospital4`, `dispatcher` or `admin`, each followed by
`@example.com`. The local password is `local-only-password`; set `SEED_PASSWORD` before the
first start to change it.

### See inside it

This adds dashboards, traces and alerts, and needs about 1 GB more memory:

```
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up --build
```

Open http://localhost:3000 and choose **RapidAid operations**. To follow one request, copy the
`X-Trace-Id` header of any API answer and search for it in Explore, under Tempo.

### Add a language model

Any service with the common chat interface works. Put its address, model and key into `.env`, a file
that Git ignores, and start one more program. Notes are then sent to that service.

```
LLM_URL=https://.../v1
LLM_MODEL=...
LLM_KEY=...
```

```
docker compose --profile model up --build
```

Without it, or when it is down, everything else works the same.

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
[OSRM](https://project-osrm.org) server. Map images come from OpenStreetMap's public servers,
which are fine for a demo but not for heavy use.

Failure drills, while it is running: `python drills/run.py`. They stop and restart containers.

Load test, on a separate copy: `python load-tests/run.py`. Simulator, from `backend`:
`uv run python -m app.simulation.compare`.

## Folders

| Folder | Holds |
|---|---|
| `backend` | FastAPI application and tests |
| `frontend` | React web app |
| `e2e` | Browser tests of whole trips |
| `drills` | Breaks each part on purpose and checks that no patient is lost |
| `simulator` | Results and assumptions of the city simulator |
| `load-tests` | One busy minute against the whole system, with results |
| `infra` | Dashboards and alert rules, and Terraform for a live server |
| `docs/decisions` | Why the system is built this way |
| `docs/screens` | Screen sketches: open `index.html` in a browser |
| `docs/engineering-log.md` | Bugs, causes and fixes |
| `docs/demo-script.md` | A two-minute tour |
