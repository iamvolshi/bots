"""ELLE reasoning: every new lesson candidate is judged (CONCLUDED /
REJECTED / GRAY) before it becomes a lesson, on the ELLE route.

Never a live model: the judgment call is a stub reply function (a test
double) behind the real adapter (elle_judgment.make_judge), and the HTTP
layer is a fake aiohttp session where the request itself is checked. No
real key, no real model call.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import connector as conn
from bot import model as m
from bot.config import ConfigError, PROVIDERS, Route, elle_route
from bot.engines import EngineLoop
from bot.engines import elle_judgment as ej
from bot.engines.elle import ElleEngine
from bot.model import ModelError

SPEAKER = "Stub Speaker"
LESSON = f"{SPEAKER} loves thunderstorms at night"
ROUTE = Route(provider="stub-provider", model="stub-model", api_key="stub-key", url="")

ENV = ("ELLE_PROVIDER", "ELLE_MODEL", "SUBQ_API_KEY", "SUBQ_MODEL", "META_MODEL_API_KEY", "MODEL_API_KEY",
       "INCEPTION_API_KEY", "NVIDIA_API_KEY", "NVIDIA_MODEL", "OPENROUTER_API_KEY")


@pytest.fixture
def env(monkeypatch):
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


class StubModel:
    """A test double for the bridge: answers each judgment call in turn."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, route, user_text, history, system_prompt, engine_context):
        self.calls.append({"route": route, "user_text": user_text, "history": history,
                           "system_prompt": system_prompt, "engine_context": engine_context})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def loop_with(tmp_path, stub):
    loop = EngineLoop(data_dir=tmp_path, elle_judge=ej.make_judge(ROUTE, reply_fn=stub) if stub else None)
    loop.boot()
    return loop


def turn(loop, text):
    """One user turn and a reply through the loop; returns (ctx, new lessons)."""
    ctx = loop.run(user_text=text, channel_id=1, trigger="test", author_name=SPEAKER)
    new = loop.record_reply(channel_id=1, reply="stub reply", ctx=ctx, author_name="Frankenstein")
    return ctx, new


def log_rows(tmp_path):
    p = tmp_path / "elle-lessons.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


def judged(stub, text):
    return sum(1 for c in stub.calls if f"Candidate lesson: {text}\n" in c["user_text"])


# -- the proof -------------------------------------------------------------


def test_1_concluded_becomes_a_lesson_and_is_injected_next_turn(tmp_path):
    stub = StubModel("CONCLUDED")
    loop = loop_with(tmp_path, stub)
    _, new = turn(loop, "I love thunderstorms at night")
    assert new == [LESSON]
    assert loop.elle.lessons() == [LESSON]
    ctx, _ = turn(loop, "what do you know about me?")
    assert LESSON in ctx.lessons  # injected into the next turn's prompt
    assert LESSON in ctx.to_text()
    row = log_rows(tmp_path)[0]
    assert (row["text"], row["source"], row["verdict"], row["kind"]) == (LESSON, "derived:preference", "concluded", "derived")


def test_2_rejected_is_discarded_logged_and_never_judged_again(tmp_path):
    stub = StubModel("REJECTED")
    loop = loop_with(tmp_path, stub)
    _, new = turn(loop, "I love thunderstorms at night")
    assert new == []
    assert loop.elle.lessons() == []
    assert [(r["text"], r["verdict"]) for r in log_rows(tmp_path)] == [(LESSON, "rejected")]
    ctx, _ = turn(loop, "what do you know about me?")
    assert judged(stub, LESSON) == 1  # the next turn does not re-judge it
    assert LESSON not in ctx.lessons


def test_3_gray_is_held_never_served_never_injected(tmp_path):
    stub = StubModel("I cannot say yet")
    loop = loop_with(tmp_path, stub)
    _, new = turn(loop, "I love thunderstorms at night")
    assert new == []
    assert [(r["text"], r["verdict"]) for r in log_rows(tmp_path)] == [(LESSON, "gray")]
    ctx, _ = turn(loop, "what do you know about me?")
    assert loop.elle.lessons() == []
    assert LESSON not in ctx.lessons and LESSON not in ctx.to_text()
    assert judged(stub, LESSON) == 1  # grey stays grey in v1: no re-judgment


def test_4_a_model_error_leaves_it_unjudged_and_the_next_turn_judges_again(tmp_path):
    stub = StubModel(ModelError("model API returned HTTP 503: stub"), "CONCLUDED")
    loop = loop_with(tmp_path, stub)
    _, new = turn(loop, "I love thunderstorms at night")
    assert new == []
    assert loop.elle.lessons() == []
    assert log_rows(tmp_path) == []  # not known: nothing logged
    _, new = turn(loop, "tell me more")
    assert judged(stub, LESSON) == 2  # re-derived and re-judged
    assert new == [LESSON]
    assert loop.elle.lessons() == [LESSON]


def test_4b_an_empty_reply_or_a_timeout_also_leaves_it_unjudged(tmp_path):
    for failure in ("   ", TimeoutError("stub timeout")):
        stub = StubModel(failure)
        d = tmp_path / type(failure).__name__
        loop = loop_with(d, stub)
        _, new = turn(loop, "I love thunderstorms at night")
        assert new == [] and loop.elle.lessons() == [] and log_rows(d) == []


def test_5_unconfigured_route_runs_rules_only_with_no_judgment_call(tmp_path, env, caplog):
    assert ej.judge_from_env() is None
    assert "ELLE_PROVIDER not set" in caplog.text
    loop = loop_with(tmp_path, None)
    _, new = turn(loop, "I love thunderstorms at night")
    assert new == [LESSON]
    row = log_rows(tmp_path)[0]
    assert "verdict" not in row and row["source"] == "derived:preference"


def test_6_reload_serves_only_concluded_and_legacy_lessons(tmp_path):
    log = tmp_path / "elle-lessons.jsonl"
    rows = [
        {"text": "kept lesson", "verdict": "concluded", "source": "derived:preference", "kind": "derived", "day": 1, "tick": 1},
        {"text": "dismissed thesis", "verdict": "rejected", "source": "derived:repetition", "kind": "derived", "day": 1, "tick": 2},
        {"text": "held thesis", "verdict": "gray", "source": "derived:correction", "kind": "derived", "day": 1, "tick": 3},
    ]
    log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert ElleEngine(log_path=log).lessons() == ["kept lesson"]
    # A log from before judgment (no verdict field) is concluded by construction.
    legacy = tmp_path / "legacy.jsonl"
    legacy.write_text(json.dumps({"text": "old lesson", "source": "derived:preference", "kind": "derived", "day": 1, "tick": 1}) + "\n", encoding="utf-8")
    assert ElleEngine(log_path=legacy).lessons() == ["old lesson"]


def test_6b_rejected_and_grey_entries_are_known_after_reload(tmp_path):
    log = tmp_path / "elle-lessons.jsonl"
    log.write_text(json.dumps({"text": LESSON, "verdict": "rejected", "source": "derived:preference", "kind": "derived", "day": 1, "tick": 1}) + "\n", encoding="utf-8")
    stub = StubModel("CONCLUDED")
    engine = ElleEngine(log_path=log, judge=ej.make_judge(ROUTE, reply_fn=stub))
    history = [{"role": "user", "content": "I love thunderstorms at night", "author_name": SPEAKER}]
    assert engine.derive(history=history, day=1, tick=2) == []
    assert stub.calls == []  # never re-judged across a restart


def test_the_seam_is_unchanged_lessons_still_promoted_with_their_source(tmp_path):
    stub = StubModel("CONCLUDED", "REJECTED")
    from bot.persona import load_cartridge
    persona = load_cartridge(Path(__file__).resolve().parent.parent / "cartridges" / "frankenstein.json")
    c = conn.boot_connector(persona, tmp_path, lambda *a: "stub reply",
                            resolve=lambda mask, reg: ROUTE, elle_judge=ej.make_judge(ROUTE, reply_fn=stub))
    c.chat({"message": "I love thunderstorms at night", "persona": "Frankenstein", "register": "movie"})
    c.chat({"message": "No, I prefer rain", "persona": "Frankenstein", "register": "movie"})
    served = c.lessons()
    assert [(l["detail"], l["status"], l["event_type"]) for l in served] == [
        (f"{conn.CONNECTOR_SPEAKER} loves thunderstorms at night", "promoted", "derived:preference"),
    ]  # the rejected candidates of the second turn are never served


# -- the request and the ladder --------------------------------------------------


def test_the_request_carries_only_the_candidate_and_its_rule(tmp_path):
    stub = StubModel("CONCLUDED")
    loop = loop_with(tmp_path, stub)
    turn(loop, "I love thunderstorms at night")
    call = stub.calls[0]
    assert call["route"] is ROUTE
    assert call["system_prompt"] == "You judge whether a lesson derived about a user is sound. Reply with exactly one verdict word."
    assert call["user_text"] == (
        f"Candidate lesson: {LESSON}\n"
        "Derived by rule: preference\n"
        "Verdict: CONCLUDED (form definitive rule), REJECTED (thesis dismissed), "
        "or GRAY (remain under developmental observation)."
    )
    assert call["history"] == [] and call["engine_context"] == ""


def test_the_vocabulary_is_real_elles_byte_for_byte():
    # volshi-ai/ELLE @ 4857df8, JudgmentStrategy.judgment_vocabulary().
    assert ej.VOCABULARY == (
        "CONCLUDED (form definitive rule), REJECTED (thesis dismissed), "
        "or GRAY (remain under developmental observation)."
    )


@pytest.mark.parametrize("reply, verdict", [
    ("CONCLUDED", "CONCLUDED"),
    ("  concluded.\n", "CONCLUDED"),
    ("REJECTED", "REJECTED"),
    ("Not CONCLUDED: REJECTED", "REJECTED"),  # both keywords: REJECTED is checked first
    ("CONCLUDED, or maybe rejected", "REJECTED"),
    ("GRAY", "GRAY"),
    ("I am not sure", "GRAY"),
])
def test_the_ladder(reply, verdict):
    assert ej.verdict_of(reply) == verdict


# -- config: the ELLE route -------------------------------------------------------


def test_elle_route_unset_is_none(env):
    assert elle_route() is None


def test_elle_route_resolves_savant(env):
    env.setenv("ELLE_PROVIDER", "subq")
    env.setenv("ELLE_MODEL", "subq-savant-1.4")
    env.setenv("SUBQ_API_KEY", "stub-subq-key")
    r = elle_route()
    assert r.public() == {"provider": "subq", "model": "subq-savant-1.4"}


@pytest.mark.parametrize("provider, model, key, missing", [
    ("carrier-pigeon", "stub", None, "ELLE_PROVIDER must be one of"),
    ("subq", "", "stub-k", "ELLE_MODEL not set"),
    ("subq", "   ", "stub-k", "ELLE_MODEL not set"),
    ("subq", "subq-savant-1.4", None, "SUBQ_API_KEY not set"),
])
def test_elle_route_never_guesses(env, provider, model, key, missing):
    env.setenv("ELLE_PROVIDER", provider)
    env.setenv("ELLE_MODEL", model)
    if key:
        env.setenv("SUBQ_API_KEY", key)
    with pytest.raises(ConfigError, match=missing):
        elle_route()
    assert "subq" in PROVIDERS


def test_connector_boot_warns_rules_only_and_refuses_a_bad_route(tmp_path, env, capsys):
    env.setenv("DATA_DIR", str(tmp_path))
    env.setenv("PORT", "not-a-port")  # stop main after boot, before serving
    env.setattr(conn, "load_dotenv", lambda _p: None)
    assert conn.main([]) == 2
    assert "ELLE_PROVIDER not set" in capsys.readouterr().err
    env.setenv("ELLE_PROVIDER", "carrier-pigeon")
    assert conn.main([]) == 2
    assert "ELLE route error: ELLE_PROVIDER must be one of" in capsys.readouterr().err


# -- the bridge and the token cap --------------------------------------------------


def fake_http(monkeypatch, content="CONCLUDED"):
    seen = []

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": content}}]}

        async def text(self):
            return ""

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            seen.append({"url": url, "json": json})
            return FakeResp()

    monkeypatch.setattr(m.aiohttp, "ClientSession", FakeSession)
    return seen


def test_the_judgment_call_sends_a_2000_token_cap_and_temperature_1_on_subq(monkeypatch):
    seen = fake_http(monkeypatch)
    route = Route(provider="subq", model="stub-subq-model", api_key="stub-key", url="")
    assert ej.make_judge(route)(LESSON, "preference") == "CONCLUDED"
    payload = seen[0]["json"]
    assert payload["max_tokens"] == ej.JUDGMENT_MAX_TOKENS == 2000
    assert payload["temperature"] == 1
    assert [msg["role"] for msg in payload["messages"]] == ["system", "user"]


def test_max_tokens_defaults_are_unchanged(monkeypatch):
    seen = fake_http(monkeypatch, "stub reply")
    for provider, cap in (("subq", m.DEFAULT_MAX_TOKENS), ("meta", 4000), ("nvidia", 4000), ("mercury", 4000), ("openrouter", m.DEFAULT_MAX_TOKENS)):
        asyncio.run(m.generate_reply(provider=provider, model="stub", api_key="k", meta_url="", user_text="hi"))
        assert seen[-1]["json"]["max_tokens"] == cap


def test_the_bridge_works_inside_a_running_event_loop(monkeypatch):
    # The Discord bot records replies (and so runs ELLE) from its event loop.
    seen = fake_http(monkeypatch)
    route = Route(provider="subq", model="stub-subq-model", api_key="stub-key", url="")
    judge = ej.make_judge(route)

    async def inside_a_loop():
        return judge(LESSON, "preference")

    assert asyncio.run(inside_a_loop()) == "CONCLUDED"
    assert len(seen) == 1


def test_the_connector_reply_still_uses_the_same_bridge(monkeypatch):
    seen = fake_http(monkeypatch, "stub voice reply")
    route = Route(provider="meta", model="stub-meta", api_key="stub-key", url="")
    assert conn.model_reply_fn()(route, "hi", [], "voice", "ENGINE CONTEXT") == "stub voice reply"
    assert seen[0]["json"]["max_tokens"] == 4000
