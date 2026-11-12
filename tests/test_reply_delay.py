"""Reply-delay tests (Darren, 2026-11-05: "i need them to wait at
least 5 seconds before they reply"; that evening: "crank it to
15 seconds").

Every reply waits at least 15 seconds from its triggering message
before it is sent. The delay is enforced in one place — _send —
so it covers mentions, replies, commands, ambient replies, join
greetings and room starters. The model call may already have
taken part of that time, so the wait is only the remainder; the
delay is a pause, never a drop, so the bot-to-bot free-up rule
(chain cap 5 per bot, human resets it) still works. No token, no
network, no Discord connection, no real sleeping: asyncio.sleep
is stubbed out wherever a test would otherwise wait.
"""
import logging
import sys
import time
from itertools import count
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.bot import REPLY_DELAY_S, VolshiBot
from bot.config import Config
from bot.engines import EngineLoop
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent
CARTRIDGE = REPO / "cartridges" / "archetron.json"
ELARA_ID = 1567844654722846760
DARREN_ID = 1500742985783050280
_MSG_IDS = count(1)


def _make_bot(tmp_path, join_greet=False):
    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    return VolshiBot(
        Config(discord_token="x", model_api_key="x", join_greet=join_greet),
        load_cartridge(CARTRIDGE),
        logging.getLogger("test"),
        engines=loop,
    )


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


def _message(author, text, channel, mentions=None):
    return SimpleNamespace(
        # Fake Discord message id: unique per message, so the
        # ambient-claim path (one reply per message across bots)
        # is exercised exactly as live.
        id=next(_MSG_IDS),
        author=author,
        content=text,
        mentions=mentions or [],
        reference=None,
        channel=channel,
        guild=SimpleNamespace(id=1, members=[]),
    )


def _stub_model(bot, reply="@Elara hello back"):
    """Stub _generate so paths run without a model call."""

    async def fake_generate(message, prompt, speaker=None, addressees=None,
                            system_prompt=None):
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


def _record_delay(bot):
    """Replace the delay with a recorder: no real sleeping."""
    calls: list = []

    async def rec(since=None):
        calls.append(since)

    bot._wait_reply_delay = rec
    return calls


def test_reply_delay_is_fifteen_seconds():
    assert REPLY_DELAY_S == 15.0


@pytest.mark.asyncio
async def test_send_waits_full_delay_without_trigger(tmp_path, monkeypatch):
    bot = _make_bot(tmp_path)
    sleeps: list[float] = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("bot.bot.asyncio.sleep", fake_sleep)
    channel = _Channel()
    assert await bot._send(channel, "hello", []) is True
    assert sleeps == [15.0]
    assert channel.sent == ["hello"]


@pytest.mark.asyncio
async def test_send_waits_only_remainder_when_model_was_slow(
    tmp_path, monkeypatch
):
    bot = _make_bot(tmp_path)
    sleeps: list[float] = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("bot.bot.asyncio.sleep", fake_sleep)
    # Trigger arrived 16 seconds ago: the 15 seconds are already spent.
    assert await bot._send(
        _Channel(), "hello", [], since=time.monotonic() - 16.0
    ) is True
    assert sleeps == []


@pytest.mark.asyncio
async def test_send_waits_remainder_when_model_was_fast(
    tmp_path, monkeypatch
):
    bot = _make_bot(tmp_path)
    sleeps: list[float] = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("bot.bot.asyncio.sleep", fake_sleep)
    # Trigger arrived 2 seconds ago: 13 seconds remain.
    assert await bot._send(
        _Channel(), "hello", [], since=time.monotonic() - 2.0
    ) is True
    assert len(sleeps) == 1
    assert 12.5 < sleeps[0] <= 13.0


@pytest.mark.asyncio
async def test_reply_to_passes_trigger_time_to_send(tmp_path):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    sent: list = []

    async def fake_send(channel, text, members, **kwargs):
        sent.append(kwargs)
        return True

    bot._send = fake_send
    channel = _Channel()
    msg = _message(
        _author(DARREN_ID, False), "@ARCHETRON hi", channel,
    )
    received = time.monotonic()
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True, received) is True
    assert len(sent) == 1
    assert sent[0].get("since") == received
    assert time.monotonic() - sent[0]["since"] < 15.0


@pytest.mark.asyncio
async def test_ambient_passes_trigger_time_to_send(tmp_path):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    sent: list = []

    async def fake_send(channel, text, members, **kwargs):
        sent.append(kwargs)
        return True

    bot._send = fake_send
    channel = _Channel()
    msg = _message(
        _author(DARREN_ID, False),
        "Hello everyone, how are you doing today?",
        channel,
    )
    received = time.monotonic()
    assert await bot._ambient(msg, msg.content, received) is True
    assert len(sent) == 1
    assert sent[0].get("since") == received
    assert time.monotonic() - sent[0]["since"] < 15.0


@pytest.mark.asyncio
async def test_help_reply_waits(tmp_path):
    bot = _make_bot(tmp_path)
    calls = _record_delay(bot)
    channel = _Channel()
    msg = _message(_author(DARREN_ID, False), "!help", channel)
    await bot._on_message(msg)
    assert len(calls) == 1
    assert calls[0] is not None
    assert channel.sent == [bot._persona.help_text]


@pytest.mark.asyncio
async def test_long_message_deflection_waits(tmp_path):
    bot = _make_bot(tmp_path)
    calls = _record_delay(bot)
    channel = _Channel()
    text = "@ARCHETRON " + "x" * 1100
    msg = _message(_author(DARREN_ID, False), text, channel)
    received = time.monotonic()
    assert await bot._reply_to(msg, text, False, True, received) is False
    assert len(calls) == 1
    assert calls[0] == received
    assert channel.sent == [bot._persona.deflect_long_message]


@pytest.mark.asyncio
async def test_join_greet_waits_full_delay(tmp_path):
    bot = _make_bot(tmp_path, join_greet=True)
    channel = _Channel(name="general")
    guild = SimpleNamespace(
        text_channels=[channel], members=[], id=1,
    )

    async def fake_call_model(*args, **kwargs):
        return "Hello, welcome in."

    bot._call_model = fake_call_model
    sent: list = []

    async def fake_send(ch, text, members, **kwargs):
        sent.append(kwargs)
        return True

    bot._send = fake_send
    member = SimpleNamespace(bot=False, display_name="Newbie", guild=guild)
    await bot.on_member_join(member)
    assert len(sent) == 1
    # No trigger message: the full 15 seconds apply.
    assert sent[0].get("since") is None


@pytest.mark.asyncio
async def test_starter_waits_full_delay(tmp_path):
    bot = _make_bot(tmp_path)
    channel = _Channel()
    bot._ambient_channel_ids.add(channel.id)
    bot._last_message[channel.id] = time.monotonic() - 5 * 3600
    bot.get_channel = lambda channel_id: channel

    async def fake_call_model(*args, **kwargs):
        return "The room has been quiet."

    bot._call_model = fake_call_model
    sent: list = []

    async def fake_send(ch, text, members, **kwargs):
        sent.append(kwargs)
        return True

    bot._send = fake_send
    await bot._starter_loop.coro(bot)
    assert len(sent) == 1
    # No trigger message: the full 15 seconds apply.
    assert sent[0].get("since") is None


@pytest.mark.asyncio
async def test_bot_chain_cap_still_blocks_21st_reply(tmp_path):
    # The delay is a pause, not a drop: the 5-reply cap still
    # stops a runaway bot-to-bot chain.
    from bot.bot import BOT_CHAIN_LIMIT

    bot = _make_bot(tmp_path)
    _stub_model(bot)

    async def fake_send(channel, text, members, **kwargs):
        return True

    bot._send = fake_send
    bot._bot_chain[111] = BOT_CHAIN_LIMIT
    channel = _Channel()
    msg = _message(_author(ELARA_ID, True, "Elara"), "@ARCHETRON hi", channel)
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True) is False
