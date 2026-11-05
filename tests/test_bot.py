"""Tests for the VOLSHi bots. No token, no network, no Discord connection.

Run: python -m pytest tests/ -q
Covers the rules that must not drift: rate limiting, config failing
cleanly without a token, the cartridge loader (flat + CHIMERA),
the engine loop (TEMPE -> KATIE -> ERIE -> ELLE, ARCHE directing),
and the Meta provider endpoint.
"""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.config import ConfigError, load_config
from bot.persona import load_cartridge
from bot.ratelimit import RateLimiter

CARTRIDGE = Path(__file__).resolve().parent.parent / "cartridges" / "archetron.json"
ELARA_CARTRIDGE = (
    Path(__file__).resolve().parent.parent / "cartridges" / "elara.json"
)


def test_rate_limiter_allows_first_then_blocks_within_window():
    limiter = RateLimiter(window=5.0)
    assert limiter.allow(1, now=100.0) is True
    assert limiter.allow(1, now=102.0) is False
    assert limiter.allow(2, now=102.0) is True  # a different user
    assert limiter.allow(1, now=106.0) is True  # window passed


def test_config_fails_cleanly_without_token(monkeypatch, tmp_path):
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    monkeypatch.delenv("META_MODEL_API_KEY", raising=False)
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="DISCORD_TOKEN not set"):
        load_config(env_path=tmp_path / ".env")


def test_config_defaults_to_meta_contributor(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_TOKEN", "dummy")
    monkeypatch.setenv("META_MODEL_API_KEY", "dummy")
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("MODEL_NAME", raising=False)
    cfg = load_config(env_path=tmp_path / ".env")
    assert cfg.model_provider == "meta"
    assert cfg.model_name == "muse-spark-1.3-contributor"
    assert cfg.meta_model_api_url == "https://api.meta.ai/v1/chat/completions"


def test_cartridge_loads_archetron():
    persona = load_cartridge(CARTRIDGE)
    assert persona.name == "ARCHETRON"
    assert persona.command == "!archetron"
    assert persona.model_provider == "meta"
    assert persona.model_name == "muse-spark-1.3-contributor"
    assert persona.ambient_channels == ("volvabard", "general")
    assert persona.source == "flat-discord"
    assert "Not an assistant" in persona.system_prompt
    # Durable memory is now the honest claim, not "restart wipes it".
    assert "record is kept" in persona.system_prompt


def test_cartridge_loads_elara_verbatim_voice():
    persona = load_cartridge(ELARA_CARTRIDGE)
    assert persona.name == "Elara"
    assert persona.command == "!elara"
    assert persona.model_provider == "meta"
    assert persona.model_name == "muse-spark-1.3-contributor"
    assert "Not an assistant. A singer and a character." in persona.system_prompt
    assert "paper, grin, consequence, skin, coat" in persona.system_prompt
    assert "I don't sing live here. Suno is where I sing." in persona.help_text


def test_cartridge_is_a_file_not_code(tmp_path):
    # A new forge persona is a JSON file: copy, rename, reload.
    data = json.loads(CARTRIDGE.read_text())
    data["name"] = "TESTBOT"
    data["command"] = "!testbot"
    path = tmp_path / "testbot.json"
    path.write_text(json.dumps(data))
    persona = load_cartridge(path)
    assert persona.name == "TESTBOT"
    assert persona.command == "!testbot"


def test_cartridge_missing_field_fails(tmp_path):
    data = json.loads(CARTRIDGE.read_text())
    del data["system_prompt"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="system_prompt"):
        load_cartridge(path)


def test_other_bots_are_not_ignored():
    from bot.bot import trigger_kind

    assert trigger_kind("@ARCHETRON hi", True, False, True, "!archetron") == "reply"
    assert trigger_kind("hi", False, True, True, "!archetron") == "reply"
    assert trigger_kind("!archetron hi", False, False, True, "!archetron") is None
    assert trigger_kind("!help", False, False, True, "!archetron") is None
    assert trigger_kind("!archetron hi", False, False, False, "!archetron") == "reply"
    assert trigger_kind("!help", False, False, False, "!archetron") == "help"
    assert trigger_kind("hello", False, False, False, "!archetron") is None


def test_tempe_day_is_the_only_constant():
    from bot.engines.tempe import absolute_day, week_start_day, year_container

    # Day 0 is 1970-01-01; the count never resets.
    assert absolute_day(date(1970, 1, 1)) == 0
    assert absolute_day(date(1970, 1, 2)) == 1
    assert absolute_day(date(2026, 11, 5)) > absolute_day(date(2026, 1, 1))
    # 2026 is a 365-day year; Dec 31 is the remainder day (day 365).
    year, day_index, year_length, is_remainder = year_container(date(2026, 12, 31))
    assert (year, day_index, year_length, is_remainder) == (2026, 364, 365, True)
    # 2024 is a leap container: 366 days, no remainder day.
    assert year_container(date(2024, 12, 31))[2:] == (366, False)
    # Weeks are 7-day containers from day 0 and can straddle a year.
    assert week_start_day(7) == 7
    assert week_start_day(6) == 0
    assert week_start_day(absolute_day(date(2026, 12, 31))) % 7 == 0


def test_tempe_ticks_are_monotonic_and_persist(tmp_path):
    from bot.engines.tempe import TempeSocket

    state = tmp_path / "tempe-state.json"
    tempe = TempeSocket(state_path=state)
    assert tempe.stamp().tick == 0
    assert tempe.stamp().tick == 1
    assert tempe.stamp().tick == 2
    # Restart: the tick continues, it does not reset to 0.
    tempe2 = TempeSocket(state_path=state)
    assert tempe2.stamp().tick == 3
    assert tempe2.stamp().tick == 4


def test_kid_tag_is_32_chars_and_round_trips():
    from bot.engines.kid import kid_split, kid_tag

    tag = kid_tag(birth_tick=7, born_at_unix=1762340000, seq=0)
    assert len(tag) == 32
    assert kid_split(tag) == (7, 1762340000, 0)
    assert kid_tag(7, 1762340000, 1) != tag
    assert kid_split("not-a-tag") is None


def test_katie_registers_turn_with_real_kid_and_trust(tmp_path):
    from bot.engines.katie import KatieKernel
    from bot.engines.tempe import TempeSocket

    kernel = KatieKernel(data_dir=tmp_path)
    kid = kernel.boot(birth_tick=0)
    assert len(kid.tag) == 32
    record = kernel.register_turn(
        stamp=TempeSocket().stamp(), channel_id=123, role="user",
        content="hello", author_name="Darren", trigger="reply",
    )
    assert record.kid == kid.tag
    assert record.authority == 5
    assert abs(record.trust - 5 / 9) < 1e-9
    assert record.k_start == 0
    assert record.prev_hash == "GENESIS"
    assert len(record.entry_hash) == 64
    # Append-only log: one line, hash-chained, content stored.
    lines = (tmp_path / "k-record.jsonl").read_text().splitlines()
    assert len(lines) == 1
    logged = json.loads(lines[0])
    assert logged["kid"] == kid.tag
    assert logged["content"] == "hello"
    assert logged["entry_hash"] == record.entry_hash


def test_katie_refuses_without_birth(tmp_path):
    from bot.engines.katie import KatieError, KatieKernel
    from bot.engines.tempe import TempeSocket

    kernel = KatieKernel(data_dir=tmp_path)  # boot() never called
    with pytest.raises(KatieError, match="no KID"):
        kernel.register_turn(
            stamp=TempeSocket().stamp(), channel_id=123, role="user",
            content="hello",
        )


def test_erie_retrieves_from_durable_pool_with_provenance():
    from bot.engines.erie import ErieRetriever

    erie = ErieRetriever()
    pool = [
        {"content": "I love prog rock, Rush especially",
         "day": 20000, "tick": 3, "kid": "KID1", "event_id": "e1",
         "author_name": "Darren"},
        {"content": "Noted.", "day": 20000, "tick": 4, "kid": "KID1",
         "event_id": "e2", "author_name": "ARCHETRON"},
    ]
    hit = erie.retrieve(pool=pool, query="what prog rock do I like?")
    assert hit.found is True
    assert hit.hits[0].day == 20000
    assert hit.hits[0].tick == 3
    assert hit.hits[0].kid == "KID1"
    assert "prog rock" in hit.hits[0].text
    # Nothing in the pool: cannot-answer, not an invention.
    assert erie.retrieve(pool=pool, query="quantum zebras").found is False
    assert erie.retrieve(pool=[], query="anything").found is False


def test_elle_derives_preference_repetition_and_dedupes(tmp_path):
    from bot.engines.elle import ElleEngine

    elle = ElleEngine(log_path=tmp_path / "lessons.jsonl")
    history = [
        {"role": "user", "content": "I love prog rock", "author_name": "Darren", "day": 20000, "tick": 1},
        {"role": "assistant", "content": "Noted.", "author_name": "ARCHETRON", "day": 20000, "tick": 2},
        {"role": "user", "content": "prog rock again, Rush this time", "author_name": "Darren", "day": 20000, "tick": 3},
        {"role": "user", "content": "more prog rock please", "author_name": "Darren", "day": 20000, "tick": 4},
    ]
    new = elle.derive(history=history, day=20000, tick=4)
    assert any("loves prog rock" in lesson for lesson in new)
    assert any("'prog' comes up often" in lesson for lesson in new)
    assert elle.lessons() == new
    # Deriving again over the same history derives nothing twice.
    assert elle.derive(history=history, day=20000, tick=5) == []
    logged = [
        json.loads(line)
        for line in (tmp_path / "lessons.jsonl").read_text().splitlines()
    ]
    assert all(entry["kind"] == "derived" for entry in logged)
    assert all(entry["source"].startswith("derived:") for entry in logged)


def test_engine_loop_runs_in_order_with_real_kid(tmp_path):
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / "archetron")
    resume = loop.boot()
    ctx = loop.run(
        user_text="do you remember prog rock?",
        channel_id=123,
        trigger="reply",
        author_id=1500742985783050280,
        author_name="Darren",
    )
    assert ctx.record.kid == resume.kid
    assert len(ctx.record.kid) == 32
    assert ctx.stamp.tick == 0
    assert ctx.erie.found is False  # nothing recorded yet: cannot-answer
    assert "do not invent" in ctx.to_text()
    # Record the exchange, then the same question retrieves it.
    loop.record_reply(
        channel_id=123, reply="You love prog rock, Rush especially.",
        ctx=ctx, author_name="ARCHETRON",
    )
    ctx2 = loop.run(
        user_text="what prog rock do I like?",
        channel_id=123,
        trigger="reply",
        author_id=1500742985783050280,
        author_name="Darren",
    )
    assert ctx2.erie.found is True
    assert "[day " in ctx2.to_text() and "tick" in ctx2.to_text()
    assert "KNOWN PEOPLE" in ctx2.to_text()
    assert "Elara" in ctx2.to_text() and "ARCHETRON" in ctx2.to_text()
    assert "ungraded midpoint" in ctx2.to_text()


def test_ambient_pass_means_silence():
    from bot.bot import parse_ambient_reply

    assert parse_ambient_reply("PASS") is None
    assert parse_ambient_reply("  PASS\n") is None
    assert parse_ambient_reply("Hello, you.") == "Hello, you."


def test_ambient_candidate_first_after_silence_or_room_question():
    from bot.bot import ambient_candidate

    assert ambient_candidate("hey", None, 1000.0) is True
    assert ambient_candidate("hey", 100.0, 1000.0 + 7 * 3600) is True
    assert ambient_candidate("hey", 900.0, 1000.0) is False
    assert ambient_candidate("what do you all think?", 900.0, 1000.0) is True
    assert ambient_candidate("hi?", 900.0, 1000.0) is False


def test_ambient_allowed_cooldown_and_no_two_in_a_row():
    from bot.bot import ambient_allowed

    assert ambient_allowed(None, False, 1000.0) is True
    assert ambient_allowed(900.0, False, 1000.0) is False
    assert ambient_allowed(0.0, False, 1000.0 + 31 * 60) is True
    assert ambient_allowed(None, True, 1000.0) is False


def test_glimmer_reasoning_fallback():
    import asyncio

    import bot.model as m

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": None, "reasoning": "Hello, you."}}]}

        async def text(self):
            return ""

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, *a, **k):
            return FakeResp()

    m.aiohttp.ClientSession = FakeSession
    assert asyncio.run(m.generate_reply(
        provider="openrouter", model="meta/muse-glimmer-30b", api_key="x",
        meta_url="", user_text="hi", system_prompt="You are a test.",
    )) == "Hello, you."


def test_engine_context_is_sent_to_the_model():
    import asyncio

    import bot.model as m

    seen = {}

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": "hello back"}}]}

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
            seen["messages"] = json["messages"]
            return FakeResp()

    m.aiohttp.ClientSession = FakeSession
    out = asyncio.run(m.generate_reply(
        provider="meta", model="muse-spark-1.3-contributor", api_key="x",
        meta_url="", user_text="hi", system_prompt="You are ARCHETRON.",
        engine_context="ENGINE CONTEXT — TEMPE: day 20000",
    ))
    assert out == "hello back"
    roles = [msg["role"] for msg in seen["messages"]]
    assert roles == ["system", "system", "user"]
    assert "TEMPE" in seen["messages"][1]["content"]


@pytest.mark.asyncio
async def test_meta_provider_uses_verified_endpoint():
    import bot.model as m

    seen = {}

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": "hello back"}}]}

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
            seen["url"] = url
            seen["json"] = json
            return FakeResp()

    m.aiohttp.ClientSession = FakeSession
    out = await m.generate_reply(
        provider="meta", model="muse-spark-1.3-contributor", api_key="x",
        meta_url="", user_text="hello", system_prompt="You are ARCHETRON.",
    )
    assert out == "hello back"
    assert seen["url"] == "https://api.meta.ai/v1/chat/completions"
    assert seen["json"]["reasoning_effort"] == "minimal"


# Members intent decoupled from join greetings (2026-11-05): the
# portal toggle is on for both bots, so the bot asks for the
# member list always; the flag gates greetings only.


def _make_bot(join_greet: bool, tmp_path):
    import logging

    from bot.bot import VolshiBot
    from bot.config import Config
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    return VolshiBot(
        Config(discord_token="x", model_api_key="x", join_greet=join_greet),
        load_cartridge(CARTRIDGE),
        logging.getLogger("test"),
        engines=loop,
    )


def test_members_intent_requested_regardless_of_join_greet(tmp_path):
    assert _make_bot(join_greet=False, tmp_path=tmp_path).intents.members is True
    assert _make_bot(join_greet=True, tmp_path=tmp_path).intents.members is True


@pytest.mark.asyncio
async def test_join_greet_flag_gates_greeting_not_intent(tmp_path):
    from types import SimpleNamespace

    class ProbeMember:
        bot = False

        def __init__(self):
            self.touched: list[str] = []

        @property
        def guild(self):
            self.touched.append("guild")
            return SimpleNamespace(text_channels=[])

    # Flag off: on_member_join returns before touching the guild —
    # no greeting, no model call, nothing sent.
    member = ProbeMember()
    await _make_bot(join_greet=False, tmp_path=tmp_path).on_member_join(member)
    assert member.touched == []
    # Flag on: the handler proceeds past the gate (it looks for
    # #general; none here, so it still sends nothing).
    member2 = ProbeMember()
    await _make_bot(join_greet=True, tmp_path=tmp_path).on_member_join(member2)
    assert member2.touched == ["guild"]
