"""One busy minute against a separate copy of the system, then a check of every booking.

    python load-tests/run.py                        # the full test, about 3 minutes
    python load-tests/run.py --sos 25 --seconds 30  # smaller
    python load-tests/run.py --save after-pool      # also write load-tests/results/after-pool.json

Needs Docker and Python. Stop the normal copy first (docker compose stop) if memory is short.
The copy and its database are deleted at the end, unless --keep is given.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import NoReturn

HERE = Path(__file__).parent
PEOPLE = HERE / ".people.json"
SUMMARY = HERE / ".summary.json"
PROJECT = "rapidaid-bench"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", str(HERE.parent / "docker-compose.yml")]
COMPOSE += ["-f", str(HERE / "compose.yml"), "--project-directory", str(HERE.parent)]
PORTS = {"WEB_PORT": "15173", "API_PORT": "18000", "DB_PORT": "15432", "REDIS_PORT": "16379"}
SERVICES = ["db", "redis", "kafka", "api", "dispatcher", "relay", "notifications", "analytics"]
SERVICES += ["tracking"]
# Versions from before phase 4 had no separate process for SOS requests.
SOS_LANE = os.environ.get("SOS_LANE", "yes") == "yes"
if SOS_LANE:
    SERVICES.append("sos")

ACTIVE = "status IN ('offered', 'accepted')"
# Each query lists what breaks the rule, so an empty answer means the rule held.
RULES = {
    "no unit has two active trips": f"""SELECT ambulance_id FROM assignments WHERE {ACTIVE}
        GROUP BY 1 HAVING count(*) > 1""",
    "no incident has two active units": f"""SELECT incident_id FROM assignments WHERE {ACTIVE}
        GROUP BY 1 HAVING count(*) > 1""",
    "no two trips of one unit overlap": """SELECT 1 FROM (
        SELECT ambulance_id, occurred_at AS ends, lead(started) OVER (
            PARTITION BY ambulance_id ORDER BY started) AS next FROM (
          SELECT a.ambulance_id, a.created_at AS started, e.occurred_at
          FROM assignments a JOIN outbox_events e ON e.incident_id = a.incident_id
          WHERE a.status = 'completed' AND e.type = 'incident.completed') trips) x
        WHERE next < ends""",
    "no bed count is negative": "SELECT 1 FROM bed_inventory WHERE available < 0",
    "no finished trip still holds a bed": """SELECT 1 FROM bed_holds JOIN incidents
        ON incidents.id = incident_id WHERE bed_holds.status = 'held'
        AND incidents.status IN ('completed', 'cancelled')""",
}
FIRST_OFFER = """
    SELECT count(*), count(offered),
           percentile_cont(0.5) WITHIN GROUP (ORDER BY wait),
           percentile_cont(0.95) WITHIN GROUP (ORDER BY wait),
           max(wait)
    FROM (SELECT incidents.id, min(assignments.created_at) AS offered,
                 1000 * extract(epoch FROM min(assignments.created_at) - incidents.created_at) AS wait
          FROM incidents LEFT JOIN assignments ON incident_id = incidents.id
          GROUP BY incidents.id) first"""


SLOWEST = """
    SELECT round(total_exec_time), calls, round(mean_exec_time::numeric, 1),
           left(regexp_replace(query, '\\s+', ' ', 'g'), 110)
    FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 12"""
WAITS = """
    SELECT coalesce(wait_event_type || ':' || wait_event, 'working'),
           left(regexp_replace(query, '\\s+', ' ', 'g'), 60)
    FROM pg_stat_activity WHERE state = 'active' AND pid <> pg_backend_pid()"""


def run(*command: str, **options: object) -> str:
    done = subprocess.run(
        [*COMPOSE, *command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=os.environ | PORTS,
        **options,  # type: ignore[call-overload]
    )
    if done.returncode:
        stop_with(f"{' '.join(command[:3])} failed:\n{done.stderr[-2000:]}")
    return str(done.stdout)


def stop_with(message: str) -> NoReturn:
    if os.environ.get("GITHUB_ACTIONS"):  # shown on the page of the run, for everyone
        print("::error::" + message.replace("%", "%25").replace("\n", "%0A"))
    raise SystemExit(message)


def sql(query: str) -> list[list[str]]:
    out = run("exec", "-T", "db", "psql", "-U", "rapidaid", "-AtF", "|", "-c", query)
    return [line.split("|") for line in out.splitlines()]


def watch_waits(found: Counter[str], stop: threading.Event) -> None:
    """What the database's connections are waiting for, looked at again and again."""
    while not stop.wait(0.5):
        found.update(" | ".join(row) for row in sql(WAITS))


def watch_cpu(found: dict[str, list[float]], stop: threading.Event) -> None:
    """Which program is the busiest shows where the next limit is."""
    while not stop.is_set():
        shown = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}}"],
            capture_output=True,
            text=True,
        ).stdout
        for name, percent in re.findall(rf"{PROJECT}-(\w+)-\S+ ([\d.]+)%", shown):
            found.setdefault(name, []).append(float(percent))
        stop.wait(3)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sos", type=int, default=50, help="SOS requests per second")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--save", help="name for the results file")
    parser.add_argument("--keep", action="store_true", help="leave the copy running")
    parser.add_argument("--why", action="store_true", help="also show what the database did")
    options = parser.parse_args()
    try:
        run("down", "--volumes")
        run("up", "-d", "--build", "--wait", "--wait-timeout", "170", *SERVICES)
        people = run("exec", "-T", "api", "python", "-", input=(HERE / "prepare.py").read_text())
        PEOPLE.write_text(people)
        waits: Counter[str] = Counter()
        stop = threading.Event()
        if options.why:
            sql("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
            threading.Thread(target=watch_waits, args=(waits, stop), daemon=True).start()
        result = measure(options.sos, options.seconds)
        stop.set()
        if options.why:
            print("total ms | calls | mean ms | statement")
            print("\n".join(" | ".join(row) for row in sql(SLOWEST)))
            print("times seen | waiting for | statement")
            print("\n".join(f"{count} | {what}" for what, count in waits.most_common(12)))
    finally:
        PEOPLE.unlink(missing_ok=True)
        SUMMARY.unlink(missing_ok=True)
        if not options.keep:
            run("down", "--volumes")
    print(json.dumps(result, indent=2))
    if options.save:
        (HERE / "results").mkdir(exist_ok=True)
        text = json.dumps(result, indent=2) + "\n"
        (HERE / "results" / f"{options.save}.json").write_text(text, newline="\n")
    if result["broken_rules"]:
        sys.exit("A booking rule was broken")


def measure(sos: int, seconds: int) -> dict[str, object]:
    cpu: dict[str, list[float]] = {}
    stop = threading.Event()
    watcher = threading.Thread(target=watch_cpu, args=(cpu, stop))
    watcher.start()
    k6 = subprocess.run(
        [
            *(*COMPOSE, "run", "--rm", "--no-deps", "-T", "--user", "0"),
            *("-v", f"{HERE.resolve()}:/scripts", "-e", f"SOS_PER_SECOND={sos}"),
            *("-e", f"SECONDS={seconds}"),
            *(
                "-e",
                f"SOS_HOST={'sos' if SOS_LANE else 'api'}",
                "k6",
                "run",
                "--quiet",
                "--no-color",
            ),
            "/scripts/city.js",
        ],
        env=os.environ | PORTS,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    stop.set()
    watcher.join()
    if not SUMMARY.exists():
        stop_with(k6.stderr[-3000:])
    done = time.monotonic() + 30
    while time.monotonic() < done and sql(
        "SELECT 1 FROM incidents WHERE status = 'requested' LIMIT 1"
    ):
        time.sleep(1)
    metrics = json.loads(SUMMARY.read_text())
    [[saved, offered, median, p95, worst]] = sql(FIRST_OFFER)
    total = 12 + seconds + 8

    def spread(name: str) -> dict[str, float]:
        found = metrics[name]
        return {k: round(found[k], 1) for k in ("med", "p(95)", "max")}

    return {
        "sos_per_second": sos,
        "seconds": seconds,
        "sos_saved": int(saved),
        "sos_refused_or_failed": metrics["sos_saved"]["fails"],
        "sos_not_sent_in_time": metrics.get("dropped_iterations", {}).get("count", 0),
        "sos_ms": spread("sos_time"),
        "first_offers": int(offered),
        "first_offer_ms": {
            "med": round(float(median or 0), 1),
            "p(95)": round(float(p95 or 0), 1),
            "max": round(float(worst or 0), 1),
        },
        "positions_per_second": round(metrics["position_answers"]["count"] / total),
        "reconnections": metrics.get("reconnections", {}).get("count", 0),
        "map_freshness_ms": spread("map_freshness"),
        "busy_answers_to_drivers": metrics.get("busy_answers", {}).get("count", 0),
        "trip_steps_failed": metrics.get("trip_steps_ok", {}).get("fails", 0),
        "cpu_percent_of_one_core": {
            name: round(sorted(values)[len(values) // 2]) for name, values in sorted(cpu.items())
        },
        "broken_rules": [rule for rule, query in RULES.items() if sql(query)],
    }


if __name__ == "__main__":
    main()
