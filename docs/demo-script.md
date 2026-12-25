# Two-minute demo

Record the screen at 1440 x 900 and speak in your own words. Before you start:

```
docker compose --profile demo up --build
```

Open the control room in one window (`dispatcher@example.com`), a phone-sized window as
`caller@example.com`, and have a terminal ready.

| Time | Show | Say |
|---|---|---|
| 0:00 | Control room, ambulances moving | Which ambulance goes to which patient when there are not enough? This is a simulation. |
| 0:15 | Send an SOS as the caller. Open the case in the control room, then **Units compared** | The request is saved first, then a unit and a bed are booked together. Every choice is explained. |
| 0:40 | `docker compose exec demo python -m app.demo accident` | Now 15 people are hurt in one place. |
| 0:50 | Press **Turn on surge mode**. Open a case that says "chosen together" | The whole queue is matched at once, but a P1 always comes first. |
| 1:10 | `docker compose stop kafka`, send another SOS, `docker compose start kafka` | A part breaks during a trip. Nobody waits for it, and each message still arrives once. |
| 1:30 | **Compare strategies** | I tested the rules on 50 invented days. The surprise: better matching did not shorten the average on an ordinary day. It brought the right equipment. |
| 1:45 | The results table in `load-tests/README.md` | The load test found one slow query. This is before and after. |
| 1:55 | The repository | The code, the decisions and every script behind these numbers are here. |

Say the limits yourself: invented data, one city, one server.
