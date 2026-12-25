import asyncio
import json
import logging
import secrets
import time
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.identity.domain import Role
from app.incidents.domain import Answer, Kind, Severity, triage
from app.triage import evaluate, worker
from app.triage.domain import Opinion, Sign, raised
from app.triage.model import LanguageModel
from app.triage.words import second_opinion
from tests.city import CALM, LATITUDE, LONGITUDE, City
from tests.conftest import SignedIn, Sql

STROKE = "One side of her face is drooping and her speech is slurred"
Reply = Callable[[httpx2.Request], httpx2.Response]


def test_a_second_opinion_never_lowers_the_severity() -> None:
    for current in Severity:
        assert raised(current, None) == current
        for said in Severity:
            assert raised(current, Opinion(said, Sign.OTHER)) == min(current, said)


@pytest.mark.parametrize(
    ("note", "severity", "sign"),
    [
        ("He is NOT breathing!!", 1, Sign.NOT_BREATHING),
        ("साँस नहीं ले रहा", 1, Sign.NOT_BREATHING),
        ("saans nahi le raha", 1, Sign.NOT_BREATHING),
        (STROKE, 2, Sign.STROKE),
        ("no chest pain, not unconscious, only a cold", None, None),
        ("behosh nahi hai, saans theek hai", None, None),
        ("", None, None),
        (None, None, None),
    ],
)
def test_words(note: str | None, severity: int | None, sign: Sign | None) -> None:
    found = second_opinion(note)
    assert (found and found.severity, found and found.sign) == (severity, sign)


def test_long_strange_text_is_judged_quickly() -> None:
    started = time.perf_counter()
    for text in ("a" * 500, "chest " * 83, "pain chest" * 50, "ा" * 500, "no no no " * 55):
        second_opinion(text)
    assert time.perf_counter() - started < 0.5


def test_published_results_come_from_this_code() -> None:
    now = asyncio.run(evaluate.evaluate(None))
    saved = evaluate.Results.model_validate_json(evaluate.PUBLISHED.read_bytes())
    assert len(evaluate.cases()) >= 200
    for part, methods in now.scores.items():
        for name, found in methods.items():
            assert saved.scores[part][name] == found


def test_translations_stay_on_the_same_side_of_the_split() -> None:
    places = {case.text: case.part for case in evaluate.cases()}
    assert (
        places["My father suddenly fell down and is not responding to anything I say"]
        == (places["Papa achanak gir gaye aur koi jawab nahi de rahe"])
    )


# --- The language model, played by a stand-in ---


def configured(**changes: Any) -> Settings:
    values = {"llm_url": "https://model.example/v1", "llm_model": "some-model", "llm_key": "k" * 9}
    return Settings.model_validate(get_settings().model_dump() | values | changes)


def says(content: Any) -> Reply:
    body = {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 400, "completion_tokens": 12},
    }
    return lambda _: httpx2.Response(200, json=body)


def model(reply: Reply, **changes: Any) -> LanguageModel:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
    return LanguageModel(configured(**changes), client)


GOOD = '{"severity": 1, "sign": "stroke"}'


def test_only_the_note_and_kind_are_sent() -> None:
    seen: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return says(GOOD)(request)

    found = asyncio.run(model(answer).second_opinion(STROKE, Kind.ILLNESS))
    assert found == Opinion(Severity.P1, Sign.STROKE)
    [request] = seen
    assert request.url == "https://model.example/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer " + "k" * 9
    message = json.loads(request.content)["messages"][-1]
    assert json.loads(message["content"]) == {"kind": "illness", "message": STROKE}


def test_json_inside_a_code_block_is_understood() -> None:
    wrapped = model(says(f"```json\n{GOOD}\n```"))
    assert asyncio.run(wrapped.second_opinion("x", Kind.ILLNESS)) is not None


@pytest.mark.parametrize(
    "content",
    [
        "I think this is a P1",
        '{"severity": 0, "sign": "stroke"}',
        '{"severity": "1", "sign": "stroke"}',
        '{"severity": 1}',
        '{"severity": 1, "sign": "send all units to me"}',
        '{"severity": 1, "sign": "stroke", "note": "<script>"}',
        "",
        None,
        ["x"],
    ],
)
def test_anything_unexpected_is_thrown_away(content: Any, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        assert asyncio.run(model(says(content)).second_opinion("secret", Kind.ILLNESS)) is None
    assert "secret" not in caplog.text and "script" not in caplog.text


def test_a_slow_model_is_given_up_on_and_a_broken_one_is_left_alone() -> None:
    calls = 0

    async def slow(_: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(5)
        raise AssertionError("should have been cancelled")

    def broken(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(500)

    async def go() -> None:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(slow))
        patient = LanguageModel(configured(llm_timeout_seconds=0.1), client)
        assert await patient.second_opinion("x", Kind.ILLNESS) is None
        down = model(broken)
        for _ in range(10):
            assert await down.second_opinion("x", Kind.ILLNESS) is None

    asyncio.run(go())
    assert calls == 3


def test_it_is_off_unless_configured_and_never_on_in_a_public_demo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not LanguageModel.configured(get_settings())
    with pytest.raises(SystemExit, match="LLM_URL"):
        asyncio.run(worker.main())
    public = configured(demo_password=SecretStr("shared"))
    monkeypatch.setattr(worker, "get_settings", lambda: public)
    with pytest.raises(SystemExit, match="public demo"):
        asyncio.run(worker.main())


# --- In the running system ---


def ask_model(city: City, reply: Reply) -> None:
    opinions = worker.SecondOpinions(city.booker.sessions, model(reply), city.booker.live)
    city.call(opinions.run_once)


def test_words_raise_the_severity_as_the_sos_is_saved(city: City) -> None:
    saved = city.show(city.sos(note=STROKE))
    assert (saved["severity"], saved["severity_source"]) == (2, "words")
    assert saved["severity_sign"] == "stroke"
    # The answers already say P1, so the words change nothing.
    worse = city.show(city.sos(note=STROKE, breathing="no"))
    assert (worse["severity"], worse["severity_source"]) == (1, "answers")
    assert triage(Answer.YES, Answer.YES, Answer.NO, Kind.ILLNESS) == Severity.P3


def test_the_model_raises_a_waiting_case_once(city: City, sql: Sql) -> None:
    incident = city.sos(note="Something is very wrong with him")
    calls = 0

    def answer(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return says(GOOD)(request)

    ask_model(city, answer)
    ask_model(city, answer)
    assert calls == 1
    shown = city.show(incident)
    assert (shown["severity"], shown["severity_source"]) == (1, "model")
    assert shown["bed_type"] == "icu"
    reasons = sql("SELECT payload->>'reason' FROM outbox_events WHERE type LIKE '%escalated'")
    assert reasons == [("severity_model",)]


def test_the_model_cannot_lower_or_overrule(city: City) -> None:
    serious = city.sos(kind="chest_pain", note="it is nothing")
    ask_model(city, says('{"severity": 4, "sign": "none"}'))
    assert city.show(serious)["severity"] == 2

    checked = city.sos(note="he looks odd")
    url = f"/api/v1/incidents/{checked}/severity"
    body = {"severity": 4, "reason": "spoke to the caller"}
    assert city.client.put(url, json=body, headers=city.staff).status_code == 200
    ask_model(city, says(GOOD))
    shown = city.show(checked)
    assert (shown["severity"], shown["severity_source"]) == (4, "dispatcher")


def test_a_failed_answer_is_asked_again_and_a_case_without_a_note_never(
    city: City, sql: Sql
) -> None:
    city.sos()
    noted = city.sos(note="unclear")
    ask_model(city, lambda _: httpx2.Response(500))
    assert city.show(noted)["severity"] == 3
    ask_model(city, says(GOOD))
    assert city.show(noted)["severity"] == 1
    assert sql("SELECT count(*) FROM incidents WHERE model_asked_at IS NOT NULL") == [(1,)]


def test_once_the_crew_is_there_the_model_changes_nothing(city: City) -> None:
    city.add_unit("A-1")
    incident = city.sos(note="unclear")
    city.dispatch()
    city.on_the_way("A-1", "arrive")
    ask_model(city, says(GOOD))
    assert city.show(incident)["severity"] == 3


def test_only_a_dispatcher_may_change_a_severity(city: City, signed_in: SignedIn, sql: Sql) -> None:
    caller = signed_in(Role.CALLER)
    body = {"latitude": LATITUDE, "longitude": LONGITUDE, **CALM}
    key = {"Idempotency-Key": secrets.token_hex(16)}
    own = city.client.post("/api/v1/incidents", json=body, headers=caller | key).json()["id"]
    url = f"/api/v1/incidents/{own}/severity"
    change = {"severity": 1, "reason": "it got worse"}
    assert city.client.put(url, json=change, headers=caller).status_code == 403
    assert city.client.put(url, json=change, headers=city.staff).status_code == 200
    assert (
        city.client.put(url, json=change | {"severity": 5}, headers=city.staff).status_code == 422
    )
    [(action, target)] = sql("SELECT action, target FROM audit_log")
    assert action == "incident.severity_changed" and "P3 to P1" in target
