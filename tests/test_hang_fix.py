"""Tests for the 2026-11-05, 18:44 ET hang.

Darren's "@Elara @ARCHETRON @Caveman Would you all like to
talk to each other?" was dropped on the 30-minute ambient
cooldown on all three bots, twice (18:44:04 and 18:44:58) —
because trigger detection was a single fragile check
(`self.user in message.mentions`) and the mention objects
went missing (gateway disconnect/resume just before it), so
the question fell through to ambient. The 18:42 check-in
round had already armed the cooldown with ambient replies.

Fixes tested here:
1. Robust mention detection: a mention object, the "<@id>"
   markup in the content (raw_mentions), or the literal
   "@Name" text all count as a mention.
2. A real question to the room is never eaten by the ambient
   cooldown: a text ending with "?" gets an answer even
   inside the 30 minutes.
3. Caveman is registered (id 1568039261800898640, from his
   ready log) — "@Caveman" resolves to a real mention.
4. ELLE never learns Discord ids or person names as
   "recurring topics", and only human-authored turns count.

No token, no network, no Discord connection, no real
sleeping: asyncio.sleep is stubbed out wherever a test
would otherwise wait.
"""
import logging
import sys
import time
from itertools import count
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.bot import VolshiBot, ambient_candidate
from bot.config import Config
from bot.engines import EngineLoop
from bot.known_persons import KNOWN_MEMBERS, KNOWN_PERSONS
from bot.mentions import resolve_mentions
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent
CARTRIDGE = REPO / "cartridges" / "archetron.json"
ARCHETRON_ID = 1567893170962833508
ELARA_ID = 1567844654722846760
CAVEMAN_ID = 1568039261800898640
DARREN_ID = 1500742985783050280
_MSG_IDS = count(1)


def _make_bot(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    bot = VolshiBot(
        Config(
            discord_token="dummy",
            model_api_key="dummy",
            model_provider="meta",
            model_name="muse-spark-1.3-contributor",
        ),
        load_cartridge(CARTRIDGE),
        logging.getLogger("test"),
        engines=loop,
    )
    # Pretend the gateway logged in as ARCHETRON.
    bot._connection.user = SimpleNamespace(
        id=ARCHETRON_ID, name="ARCHETRON"
    )
    return bot


def _author(user_id, is_bot, name="Darren"):
    return SimpleNamespace(
        id=user_id, bot=is_bot, display_name=name, name=name.lower()
    )


class _Channel:
    def __init__(self, channel_id=111, name="volvabard"):
        self.id = channel_id
        self.name = name
        self.members = []
        self.sent: list[str] = []

    async def send(self, text, **kwargs):
        self.sent.append(text)
        return SimpleNamespace(id=999)


def _message(author, text, channel, mentions=None, raw_mentions=None):
    return SimpleNamespace(
        # Fake Discord message id: unique per message, so the
        # ambient-claim path (one reply per message across bots)
        # is exercised exactly as live.
        id=next(_MSG_IDS),
        author=author,
        content=text,
        mentions=mentions or [],
        raw_mentions=raw_mentions or [],
        reference=None,
        channel=channel,
        guild=SimpleNamespace(id=1, members=[]),
    )


def _stub_model(bot, reply="@Elara hello back"):
    """Stub _generate so paths run without a model call."""

    async def fake_generate(
        message, prompt, speaker=None, addressees=None, system_prompt=None
    ):
        ctx = bot._engines.run(
            user_text=prompt,
            channel_id=message.channel.id,
            trigger="reply",
            author_id=message.author.id,
            author_name=speaker or "Someone",
            self_name="ARCHETRON",
            self_description="test",
            addressee_names=tuple(addressees or ()),
        )
        return (reply, ctx)

    bot._generate = fake_generate

    # No real sleeping for the 5-second reply delay.
    async def _noop(since=None):
        return None

    bot._wait_reply_delay = _noop


# -- fix 1: robust mention detection ---------------------------------

@pytest.mark.asyncio
async def test_raw_mentions_trigger_a_reply(tmp_path):
    # The 18:44 shape: "<@ARCHETRON>" markup in the content,
    # but the mention objects went missing.
    bot = _make_bot(tmp_path)
    _stub_model(bot, reply="yes, let's talk")
    channel = _Channel()
    msg = _message(
        _author(DARREN_ID, False),
        "<@1567893170962833508> Would you all like to talk to each other?",
        channel,
        mentions=[],
        raw_mentions=[ARCHETRON_ID],
    )
    await bot._on_message(msg)
    assert len(channel.sent) == 1
    assert channel.sent[0] == "yes, let's talk"


@pytest.mark.asyncio
async def test_literal_name_text_triggers_a_reply(tmp_path, caplog):
    # "@ARCHETRON" as plain text, no mention object at all:
    # this used to fall through to ambient and vanish.
    bot = _make_bot(tmp_path)
    _stub_model(bot, reply="I'm here")
    channel = _Channel()
    msg = _message(
        _author(DARREN_ID, False),
        "@ARCHETRON are you there?",
        channel,
        mentions=[],
        raw_mentions=[],
    )
    caplog.set_level(logging.INFO)
    await bot._on_message(msg)
    assert len(channel.sent) == 1
    assert "mention text triggered reply" in caplog.text


@pytest.mark.asyncio
async def test_mention_objects_still_trigger(tmp_path):
    bot = _make_bot(tmp_path)
    _stub_model(bot, reply="hi")
    channel = _Channel()
    msg = _message(
        _author(DARREN_ID, False),
        "@ARCHETRON hi",
        channel,
        mentions=[SimpleNamespace(id=ARCHETRON_ID)],
        raw_mentions=[ARCHETRON_ID],
    )
    await bot._on_message(msg)
    assert len(channel.sent) == 1


# -- fix 2: a question is never eaten by the cooldown ----------------

@pytest.mark.asyncio
async def test_question_inside_cooldown_gets_an_answer(tmp_path, caplog):
    bot = _make_bot(tmp_path)
    _stub_model(bot, reply="yes, let's talk")
    channel = _Channel()
    now = time.monotonic()
    # The channel's one ambient slot was just used (18:42 round),
    # and the last message was long enough ago that the question
    # is a candidate — the exact 18:44 shape.
    bot._last_ambient[channel.id] = now
    bot._last_seen[(channel.id, DARREN_ID)] = now - 1000
    msg = _message(
        _author(DARREN_ID, False),
        "Would you all like to talk to each other?",
        channel,
    )
    assert ambient_candidate(msg.content, bot._last_seen[(channel.id, DARREN_ID)], now) is True
    caplog.set_level(logging.INFO)
    await bot._on_message(msg)
    assert len(channel.sent) == 1
    assert "answered inside cooldown" in caplog.text


@pytest.mark.asyncio
async def test_non_question_inside_cooldown_is_still_dropped(tmp_path, caplog):
    bot = _make_bot(tmp_path)
    _stub_model(bot, reply="should not send")
    channel = _Channel()
    now = time.monotonic()
    bot._last_ambient[channel.id] = now
    # First message after a long silence, so it IS an ambient
    # candidate — but it is a statement, not a question, so the
    # cooldown still drops it.
    bot._last_seen[(channel.id, DARREN_ID)] = now - 7 * 3600
    msg = _message(
        _author(DARREN_ID, False),
        "Just thinking out loud here in the room today.",
        channel,
    )
    await bot._on_message(msg)
    assert channel.sent == []
    assert "ambient reply dropped: cooldown (not a question)" in caplog.text


# -- fix 3: Caveman is registered -------------------------------------

def test_caveman_id_is_registered():
    # Id verified from his ready log, 2026-11-05 18:41:50 ET:
    # "ready as Caveman#3228 id=1568039261800898640".
    assert KNOWN_PERSONS[CAVEMAN_ID][0] == "Caveman"
    assert KNOWN_MEMBERS["caveman"] == CAVEMAN_ID


def test_caveman_mention_resolves_to_a_real_mention():
    assert resolve_mentions("@Caveman hi", []) == (
        f"<@{CAVEMAN_ID}> hi"
    )


def test_addressee_names_include_raw_mentions():
    from bot.bot import addressee_names

    msg = SimpleNamespace(
        mentions=[],
        raw_mentions=[ELARA_ID, CAVEMAN_ID],
    )
    assert addressee_names(msg, ARCHETRON_ID) == ["Elara", "Caveman"]


# -- fix 4: ELLE lesson spam ------------------------------------------

def test_elle_skips_discord_ids_and_bot_turns(tmp_path):
    from bot.engines.elle import ElleEngine

    elle = ElleEngine(log_path=tmp_path / "lessons.jsonl")
    # The live 18:42 shape: bot-authored messages recorded as
    # role="user" turns (seen messages), carrying raw "<@id>"
    # markup and speaker names, repeated across turns.
    history = [
        {
            "role": "user",
            "content": "hello <@1568040268630855745> archetron elara caveman",
            "author_name": "ARCHETRON",
            "author_id": ARCHETRON_ID,
            "day": 20762,
            "tick": 1,
        },
        {
            "role": "user",
            "content": "hello <@1568040268630855745> archetron elara caveman",
            "author_name": "Elara",
            "author_id": ELARA_ID,
            "day": 20762,
            "tick": 2,
        },
        {
            "role": "user",
            "content": "hello <@1568040268630855745> archetron elara caveman",
            "author_name": "Caveman",
            "author_id": CAVEMAN_ID,
            "day": 20762,
            "tick": 3,
        },
    ]
    assert elle.derive(history=history, day=20762, tick=3) == []


def test_elle_still_learns_from_humans(tmp_path):
    from bot.engines.elle import ElleEngine

    elle = ElleEngine(log_path=tmp_path / "lessons.jsonl")
    history = [
        {
            "role": "user",
            "content": "I love prog rock",
            "author_name": "Darren",
            "author_id": DARREN_ID,
            "day": 20762,
            "tick": 1,
        },
        {
            "role": "user",
            "content": "prog rock again, Rush this time",
            "author_name": "Darren",
            "author_id": DARREN_ID,
            "day": 20762,
            "tick": 2,
        },
        {
            "role": "user",
            "content": "more prog rock please",
            "author_name": "Darren",
            "author_id": DARREN_ID,
            "day": 20762,
            "tick": 3,
        },
    ]
    new = elle.derive(history=history, day=20762, tick=3)
    assert any("loves prog rock" in lesson for lesson in new)
    # A word coming up often is counting, not a topic: no lesson for it.
    assert not any("comes up often" in lesson for lesson in new)
