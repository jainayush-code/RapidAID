"""Every strategy on the same 50 invented days. Run with: python -m app.simulation.compare

Add --save to replace the published results, which the web app shows, or --check to fail if
they no longer match the code. The same seeds always give the same numbers. Takes about 30
seconds.
"""

import json
import math
import statistics
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from pydantic import BaseModel

from app.incidents.domain import Severity
from app.simulation.city import Scenario, build
from app.simulation.run import Served, StrategyName, simulate

# The penalties were tuned on seeds 1001 to 1030, so these days were never used for tuning.
SEEDS = range(1, 51)
PUBLISHED = Path(__file__).with_name("results.json")
IN_TIME_SECONDS = 900
T_95 = 2.01  # Student's t for 50 days


class Summary(BaseModel):
    """Minutes from the SOS until a unit reaches the patient."""

    average: float
    p90: float
    longest: float
    p1_average: float
    minor_average: float  # P3 and P4
    p1_p90: float
    # Percent of P1 patients reached within 15 minutes by a unit with advanced equipment.
    p1_advanced_in_time: float


class Change(BaseModel):
    """Difference from nearest-first on the same day, with a 95% confidence interval."""

    mean: float
    low: float
    high: float


class StrategyResult(BaseModel):
    strategy: StrategyName
    summary: Summary  # the average over all days
    change: dict[str, Change]


class ScenarioResult(BaseModel):
    scenario: Scenario
    incidents: int
    strategies: list[StrategyResult]


class Published(BaseModel):
    days: int
    scenarios: list[ScenarioResult]


def nearest_rank(values: Sequence[float], part: float) -> float:
    """The value that at least this part of the patients did not exceed."""
    return sorted(values)[max(0, math.ceil(part * len(values)) - 1)]


def summarise(served: Sequence[Served]) -> Summary:
    minutes = [s.response_seconds / 60 for s in served]
    urgent = [s for s in served if s.incident.severity == Severity.P1]
    urgent_minutes = [s.response_seconds / 60 for s in urgent] or [0.0]
    minor = [s.response_seconds / 60 for s in served if s.incident.severity >= Severity.P3]
    good = sum(
        s.unit.equipment == "advanced" and s.response_seconds <= IN_TIME_SECONDS for s in urgent
    )
    return Summary(
        average=statistics.fmean(minutes),
        p90=nearest_rank(minutes, 0.9),
        longest=max(minutes),
        p1_average=statistics.fmean(urgent_minutes),
        minor_average=statistics.fmean(minor or [0.0]),
        p1_p90=nearest_rank(urgent_minutes, 0.9),
        p1_advanced_in_time=100 * good / max(1, len(urgent)),
    )


def one_day(job: tuple[Scenario, int]) -> tuple[int, dict[StrategyName, Summary]]:
    scenario, seed = job
    city = build(seed, scenario)
    return len(city.incidents), {s: summarise(simulate(city, s)) for s in StrategyName}


def difference(values: Sequence[float], baseline: Sequence[float]) -> Change:
    """Day by day, because a hard day is hard for every strategy."""
    gaps = [value - base for value, base in zip(values, baseline, strict=True)]
    mean = statistics.fmean(gaps)
    margin = T_95 * statistics.stdev(gaps) / math.sqrt(len(gaps))
    return Change(mean=round(mean, 2), low=round(mean - margin, 2), high=round(mean + margin, 2))


def compare() -> Published:
    scenarios = []
    with ProcessPoolExecutor() as pool:
        for scenario in Scenario:
            days = list(pool.map(one_day, [(scenario, seed) for seed in SEEDS]))

            def column(name: str, strategy: StrategyName, days: list = days) -> list[float]:  # type: ignore[type-arg]
                return [getattr(result[strategy], name) for _, result in days]

            scenarios.append(
                ScenarioResult(
                    scenario=scenario,
                    incidents=sum(count for count, _ in days),
                    strategies=[
                        StrategyResult(
                            strategy=strategy,
                            summary=Summary(
                                **{
                                    name: round(statistics.fmean(column(name, strategy)), 2)
                                    for name in Summary.model_fields
                                }
                            ),
                            change={
                                name: difference(
                                    column(name, strategy), column(name, StrategyName.NEAREST_FIRST)
                                )
                                for name in Summary.model_fields
                            },
                        )
                        for strategy in StrategyName
                    ],
                )
            )
    return Published(days=len(SEEDS), scenarios=scenarios)


def as_table(published: Published) -> str:
    lines = []
    for result in published.scenarios:
        names = [s.strategy.replace("_", " ").capitalize() for s in result.strategies]
        title = result.scenario.replace("_", " ").capitalize()
        lines += [
            f"### {title}: {result.incidents:,} incidents over {published.days} days",
            "",
            f"| Minutes to reach the patient | {' | '.join(names)} |",
            "|---" * (len(names) + 1) + "|",
        ]
        for name, label in {
            "average": "Average",
            "p90": "90% reached within",
            "longest": "Longest wait of the day",
            "p1_average": "P1 average",
            "p1_p90": "90% of P1 reached within",
            "minor_average": "P3 and P4 average",
            "p1_advanced_in_time": "P1 with an advanced unit in 15 min",
        }.items():
            cells = []
            for strategy in result.strategies:
                unit = "%" if name == "p1_advanced_in_time" else ""
                cell = f"{getattr(strategy.summary, name):.1f}{unit}"
                if strategy.strategy != StrategyName.NEAREST_FIRST:
                    change = strategy.change[name]
                    cell += f" ({change.low:+.1f} to {change.high:+.1f})"
                cells.append(cell)
            lines.append(f"| {label} | {' | '.join(cells)} |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    results = compare()
    print(as_table(results))
    if "--save" in sys.argv:
        PUBLISHED.write_text(
            json.dumps(results.model_dump(mode="json"), indent=1) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    if "--check" in sys.argv:
        if results != Published.model_validate_json(PUBLISHED.read_bytes()):
            raise SystemExit("The published results are out of date. Run again with --save")
        print("The published results match this code.")
