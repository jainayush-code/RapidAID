"""Break the running system on purpose and check that no patient is lost.

    docker compose up -d --build --wait
    python drills/run.py            # every drill, about two minutes
    python drills/run.py kafka      # one of them

Needs only Python. It stops and starts containers, so never point it at a system in use.
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from collections.abc import Callable
from typing import Any

API = os.environ.get("BASE_URL", "http://localhost:5173") + "/api/v1"
PASSWORD = os.environ.get("SEED_PASSWORD", "local-only-password")
PLACE = {"latitude": 26.91, "longitude": 75.8}  # beside the first demo hospital
CALLER_MESSAGES = 4
HOSPITAL_MESSAGES = 3


def compose(*command: str) -> str:
    done = subprocess.run(["docker", "compose", *command], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"docker compose {' '.join(command)} failed:\n{done.stderr}")
    return done.stdout


def call(
    method: str, path: str, body: Any = None, who: dict[str, str] | None = None, **headers: str
) -> tuple[int, Any]:
    request = urllib.request.Request(
        API + path,
        json.dumps(body).encode() if body is not None else None,
        {"Content-Type": "application/json", **(who or {}), **headers},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as reply:
            return reply.status, json.loads(reply.read() or b"null")
    except urllib.error.HTTPError as error:
        text = error.read()
        return error.code, json.loads(text) if text.startswith(b"{") else None
    except OSError:
        return 0, None


def wait(what: str, check: Callable[[], Any], seconds: float = 40) -> Any:
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        if found := check():
            return found
        time.sleep(0.25)
    raise SystemExit(f"FAILED: {what} did not happen within {seconds:.0f} seconds")


def expect(what: str, true: bool) -> None:
    if not true:
        raise SystemExit(f"FAILED: {what}")


def sign_in(email: str, password: str = PASSWORD) -> dict[str, str]:
    status, reply = call("POST", "/auth/login", {"email": email, "password": password})
    expect(f"sign in as {email} (got {status})", status == 200)
    return {"Authorization": f"Bearer {reply['access_token']}"}


def sql(query: str) -> list[list[str]]:
    out = compose("exec", "-T", "db", "psql", "-U", "rapidaid", "-AtF", "|", "-c", query)
    return [line.split("|") for line in out.splitlines()]


class Trip:
    """A new caller, so earlier drills cannot affect the result."""

    def __init__(self) -> None:
        email = f"drill-{uuid.uuid4().hex}@example.com"
        call("POST", "/auth/register", {"email": email, "password": PASSWORD})
        self.caller = sign_in(email)
        self.key = uuid.uuid4().hex
        self.id = 0

    def sos(self) -> int:
        body = {**PLACE, "awake": "yes", "breathing": "yes", "bleeding": "no", "kind": "illness"}
        headers = {"Idempotency-Key": self.key}
        status, reply = call("POST", "/incidents", body, self.caller, **headers)
        if status == 202:
            self.id = reply["id"]
        return status

    def status(self) -> str:
        return (call("GET", f"/incidents/{self.id}", who=self.caller)[1] or {}).get("status", "")

    def drive(self) -> None:
        def offer() -> Any:
            trip = call("GET", "/trips/current", who=DRIVER)[1]
            return trip if trip and trip["incident_id"] == self.id else None

        trip = wait("an offer to the driver", offer)
        expect("accept", call("POST", f"/trips/{trip['id']}/accept", who=DRIVER)[0] == 200)
        for step in ("arrive", "depart", "complete"):
            url = f"/trips/{trip['id']}/advance"
            expect(step, call("POST", url, {"step": step}, DRIVER)[0] == 200)
        expect("the trip is complete", self.status() == "completed")

    def messages(self) -> Counter[str]:
        rows = sql(
            f"""SELECT role, message FROM notifications JOIN users ON users.id = user_id
                WHERE incident_id = {self.id}"""
        )
        return Counter(f"{role}: {message}" for role, message in rows)

    def expect_each_message_once(self) -> None:
        total = CALLER_MESSAGES + HOSPITAL_MESSAGES
        wait("every notification", lambda: self.messages().total() >= total)
        time.sleep(2)  # long enough for a wrong second copy to arrive
        found = self.messages()
        expect(f"each message once, got {found}", found.total() == len(found) == total)


def kafka() -> None:
    """Kafka down: trips continue, and messages arrive later, once each."""
    compose("stop", "-t", "3", "kafka")
    trip = Trip()
    expect("SOS saved", trip.sos() == 202)
    trip.drive()
    expect("no message yet", trip.messages().total() == 0)
    compose("start", "kafka")
    trip.expect_each_message_once()


def notifications() -> None:
    """The notifications program killed: nothing is missed or doubled."""
    trip = Trip()
    expect("SOS saved", trip.sos() == 202)
    compose("kill", "notifications")
    trip.drive()
    compose("start", "notifications")
    trip.expect_each_message_once()


def redis() -> None:
    """Redis down: SOS and booking still work."""
    compose("stop", "-t", "2", "redis")
    try:
        trip = Trip()
        started = time.monotonic()
        expect("SOS saved", trip.sos() == 202)
        expect("SOS answered quickly", time.monotonic() - started < 3)
        trip.drive()
    finally:
        compose("start", "redis")


def dispatcher() -> None:
    """The dispatcher killed: a waiting patient is picked up when it returns."""
    compose("kill", "dispatcher")
    trip = Trip()
    expect("SOS saved", trip.sos() == 202)
    time.sleep(2)
    expect("still waiting", trip.status() == "requested")
    compose("start", "dispatcher")
    trip.drive()


def tracking() -> None:
    """Live tracking down: trips do not notice."""
    compose("stop", "-t", "2", "tracking")
    try:
        trip = Trip()
        expect("SOS saved", trip.sos() == 202)
        trip.drive()
    finally:
        compose("start", "tracking")


def database() -> None:
    """PostgreSQL down: the caller is told at once, and everything recovers unaided."""
    trip = Trip()
    compose("stop", "-t", "5", "db")
    status = trip.sos()
    compose("start", "db")
    expect(f"a clear 503 for the caller, got {status}", status == 503)
    wait("the same SOS to succeed", lambda: trip.sos() == 202)
    trip.drive()
    trip.expect_each_message_once()


def check_rules() -> None:
    active = "status IN ('offered', 'accepted')"
    rules = {
        "no unit has two active trips": f"""SELECT ambulance_id FROM assignments WHERE {active}
            GROUP BY 1 HAVING count(*) > 1""",
        "no incident has two active units": f"""SELECT incident_id FROM assignments WHERE {active}
            GROUP BY 1 HAVING count(*) > 1""",
        "no bed count is negative": "SELECT 1 FROM bed_inventory WHERE available < 0",
        "no finished trip still holds a bed": """SELECT 1 FROM bed_holds JOIN incidents
            ON incidents.id = incident_id WHERE bed_holds.status = 'held'
            AND incidents.status IN ('completed', 'cancelled')""",
    }
    for rule, query in rules.items():
        expect(rule, not sql(query))
    wait(
        "every event to reach Kafka",
        lambda: sql("SELECT count(*) FROM outbox_events WHERE sent_at IS NULL") == [["0"]],
    )
    missing = """SELECT count(*) FROM outbox_events WHERE event_id NOT IN
                 (SELECT event_id FROM trip_events)"""
    wait("every event to reach analytics", lambda: sql(missing) == [["0"]])


def start_clean() -> None:
    """Cases left open by something else would be served first and confuse the result."""
    staff = sign_in("dispatcher@example.com")
    call("PUT", "/city/mode", {"surge": False}, staff)
    for incident in call("GET", "/incidents?limit=100", who=staff)[1]["items"]:
        if incident["status"] not in ("completed", "cancelled"):
            call("POST", f"/incidents/{incident['id']}/cancel", who=staff)


def keep_reporting() -> None:
    """The driver's phone: dispatch ignores units it has not heard from."""
    while True:
        call("POST", "/ambulances/mine/position", PLACE, DRIVER)
        time.sleep(5)


DRILLS = [kafka, notifications, redis, dispatcher, tracking, database]

if __name__ == "__main__":
    chosen = [drill for drill in DRILLS if drill.__name__ in sys.argv[1:]] or DRILLS
    start_clean()
    DRIVER = sign_in("driver1@example.com")
    status, _ = call("PATCH", "/ambulances/mine", {"online": True, **PLACE}, DRIVER)
    expect("the demo driver is free", status == 200)
    threading.Thread(target=keep_reporting, daemon=True).start()
    for drill in chosen:
        started = time.monotonic()
        drill()
        print(f"passed in {time.monotonic() - started:4.0f} s  {drill.__doc__}", flush=True)
    check_rules()
    print("All rules hold: nothing double booked, lost or stuck.")
