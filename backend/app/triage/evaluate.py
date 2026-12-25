"""How often each way of judging a call is wrong. Run with: python -m app.triage.evaluate

    --save     replace the published results
    --check    fail if they no longer match the code (without the language model)

The language model takes part when LLM_URL and LLM_MODEL are set. That sends the invented calls to
the service and may cost money. Set LLM_PRICE_IN and LLM_PRICE_OUT, in dollars per million tokens,
to have the cost worked out.
"""

import asyncio
import os
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.incidents.domain import Answer, Kind, Severity, triage
from app.triage.domain import Opinion, raised
from app.triage.model import LanguageModel
from app.triage.words import second_opinion

HERE = Path(__file__).parent
PUBLISHED = HERE / "results.json"
ANSWERS = {"y": Answer.YES, "n": Answer.NO, "?": Answer.NOT_SURE}
AT_ONCE = 4


@dataclass(frozen=True)
class Case:
    part: str
    language: str
    right: Severity
    by_answers: Severity
    kind: Kind
    text: str


class Score(BaseModel):
    """Serious means P1 or P2. A missed case was judged less serious than it is."""

    serious: int
    missed: int
    missed_p1: int
    minor: int
    false_alarms: int


class ModelRun(BaseModel):
    model: str
    failures: int
    seconds_median: float
    seconds_p95: float
    tokens_in: int
    tokens_out: int
    dollars_per_1000_calls: float | None


class Results(BaseModel):
    scores: dict[str, dict[str, Score]]  # part, then method
    by_language: dict[str, dict[str, Score]]  # held-out calls only
    model_run: ModelRun | None


def cases() -> list[Case]:
    found = []
    for name, parts in (("cases", ("development", "held_out")), ("cases_indirect", ("indirect",))):
        seen: Counter[tuple[str, str]] = Counter()
        for line in (HERE / f"{name}.txt").read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            language, right, pressed, kind, text = line.split("|")
            awake, breathing, bleeding = (ANSWERS[letter] for letter in pressed)
            # The Hindi calls translate the English ones in the same order. Splitting by place
            # keeps a call and its translations on the same side.
            part = parts[seen[language, right] % len(parts)]
            seen[language, right] += 1
            by_answers = triage(awake, breathing, bleeding, Kind(kind))
            found.append(Case(part, language, Severity(int(right)), by_answers, Kind(kind), text))
    return found


def score(judged: list[tuple[Case, Severity]]) -> Score:
    serious = [(case, level) for case, level in judged if case.right <= Severity.P2]
    minor = [level for case, level in judged if case.right > Severity.P2]
    return Score(
        serious=len(serious),
        missed=sum(level > case.right for case, level in serious),
        missed_p1=sum(level > case.right for case, level in serious if case.right == Severity.P1),
        minor=len(minor),
        false_alarms=sum(level <= Severity.P2 for level in minor),
    )


async def ask_model(settings: Settings, every: list[Case]) -> tuple[list[Opinion | None], ModelRun]:
    model = LanguageModel(settings)
    turns = asyncio.Semaphore(AT_ONCE)
    seconds: list[float] = []

    async def ask(case: Case) -> Opinion | None:
        async with turns:
            model.resting_until = 0.0  # here every call must be tried
            started = time.perf_counter()
            opinion = await model.second_opinion(case.text, case.kind)
            seconds.append(time.perf_counter() - started)
            return opinion

    opinions = await asyncio.gather(*map(ask, every))
    await model.close()
    prices = os.environ.get("LLM_PRICE_IN"), os.environ.get("LLM_PRICE_OUT")
    dollars = None
    if prices[0] and prices[1]:
        total = model.usage.tokens_in * float(prices[0]) + model.usage.tokens_out * float(prices[1])
        dollars = round(total / 1e6 / len(every) * 1000, 3)
    return list(opinions), ModelRun(
        model=model.model,
        failures=model.usage.failures,
        seconds_median=round(statistics.median(seconds), 2),
        seconds_p95=round(sorted(seconds)[int(0.95 * (len(seconds) - 1))], 2),
        tokens_in=model.usage.tokens_in,
        tokens_out=model.usage.tokens_out,
        dollars_per_1000_calls=dollars,
    )


async def evaluate(settings: Settings | None) -> Results:
    every = cases()
    methods: dict[str, list[Severity]] = {
        "answers": [case.by_answers for case in every],
        "words": [raised(case.by_answers, second_opinion(case.text)) for case in every],
    }
    run = None
    if settings is not None and LanguageModel.configured(settings):
        opinions, run = await ask_model(settings, every)
        pairs = list(zip(every, opinions, strict=True))
        methods["model"] = [raised(case.by_answers, opinion) for case, opinion in pairs]
        methods["both"] = [
            raised(by_words, opinion)
            for by_words, (_, opinion) in zip(methods["words"], pairs, strict=True)
        ]

    def of(name: str, **wanted: str) -> Score:
        chosen = [
            pair
            for pair in zip(every, methods[name], strict=True)
            if all(getattr(pair[0], field) == value for field, value in wanted.items())
        ]
        return score(chosen)

    return Results(
        scores={
            part: {name: of(name, part=part) for name in methods}
            for part in ("development", "held_out", "indirect")
        },
        by_language={
            language: {name: of(name, part="held_out", language=language) for name in methods}
            for language in ("en", "hi", "hinglish")
        },
        model_run=run,
    )


LABELS = {
    "answers": "The caller's answers only",
    "words": "Answers and word list",
    "model": "Answers and language model",
    "both": "All three",
}


def as_table(results: Results) -> str:
    lines = []
    for part, methods in results.scores.items():
        lines += [
            f"### {part.replace('_', ' ').capitalize()} calls",
            "",
            "| | Serious calls missed | Of these P1 | False alarms |",
            "|---|---|---|---|",
        ]
        for name, found in methods.items():
            lines.append(
                f"| {LABELS[name]} | {found.missed} of {found.serious} | {found.missed_p1}"
                f" | {found.false_alarms} of {found.minor} |"
            )
        lines.append("")
    if run := results.model_run:
        cost = run.dollars_per_1000_calls
        lines.append(
            f"Language model: {run.model}. Half of the answers within {run.seconds_median} s, 95%"
            f" within {run.seconds_p95} s, {run.failures} without a usable answer"
            + (f", about ${cost} for 1,000 calls." if cost is not None else ".")
        )
    return "\n".join(lines)


def main() -> None:
    checking = "--check" in sys.argv
    settings = None if checking or not os.environ.get("LLM_URL") else get_settings()
    results = asyncio.run(evaluate(settings))
    print(as_table(results))
    if checking:
        saved = Results.model_validate_json(PUBLISHED.read_bytes())
        for part, methods in results.scores.items():
            if any(saved.scores[part][name] != found for name, found in methods.items()):
                raise SystemExit("The published results are out of date. Run again with --save")
        print("The published results match this code.")
    if "--save" in sys.argv:
        PUBLISHED.write_text(
            results.model_dump_json(indent=1) + "\n", encoding="utf-8", newline="\n"
        )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main()
