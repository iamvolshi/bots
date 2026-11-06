"""Free-up tests (2026-11-05, Darren: "free them up — they only
talk 3-4 passes then shut up").

The stall was silent by design: the 5-second per-user limiter ate
fast bot-to-bot replies with no log, and ambient/model drops left
no trace either. The fix: bot-to-bot replies bypass the 5-second
limiter and are capped instead by 5 replies per bot per channel
(Darren, 2026-11-05: "20 too many") (a human message resets the
chain), and every dropped reply logs a warning line. No token, no
network, no Discord connection.
"""
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.bot import BOT_CHAIN_LIMIT, VolshiBot, bot_chain_allowed
from bot.config import Config
from bot.engines import EngineLoop
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent
CARTRIDGE = REPO / "cartridges" / "archetron.json"
ELARA_ID = 1567844654722846760
NEERAJ_ID = 1564643743989113002
DARREN_ID = 1500742985783050280


def _make_bot(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    return VolshiBot(
        Config(discord_token="x", model_api_key="x"),
        load_cartridge(CARTRIDGE),
        logging.getLogger("test"),
        engines=loop,
    )


def _author(user_id, is_bot, name="Elara"):
    return SimpleNamespace(
        id=user_id, bot=is_bot, display_name=name, name=name.lower()
    )


def _channel(channel_id=111, name="volvabard"):
    return SimpleNamespace(id=channel_id, name=name, members=[])


def _message(author, text, channel, mentions=None):
    return SimpleNamespace(
        author=author,
        content=text,
        mentions=mentions or [],
        reference=None,
        channel=channel,
        guild=SimpleNamespace(id=1, members=[]),
    )


def _stub_model(bot):
    """Stub _generate/_send so _reply_to runs without a model call."""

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
        return ("@Elara hello back", ctx)

    async def fake_send(channel, text, members, **kwargs):
        return True

    bot._generate = fake_generate
    bot._send = fake_send


def test_bot_chain_allowed_caps_at_5():
    assert BOT_CHAIN_LIMIT == 5
    assert bot_chain_allowed(0) is True
    assert bot_chain_allowed(4) is True
    assert bot_chain_allowed(5) is False
    assert bot_chain_allowed(6) is False


@pytest.mark.asyncio
async def test_bot_bypasses_5s_limiter(tmp_path):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    channel = _channel()
    msg = _message(_author(ELARA_ID, True), "@ARCHETRON hi", channel)
    # Two rapid bot replies: the old 5s limiter would eat the second.
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True) is True
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True) is True
    assert bot._bot_chain[channel.id] == 2


@pytest.mark.asyncio
async def test_human_still_limited_and_drop_is_logged(tmp_path, caplog):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    channel = _channel()
    msg = _message(_author(DARREN_ID, False, "Darren"), "@ARCHETRON hi", channel)
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True) is True
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True) is False
    assert "rate limit" in caplog.text


@pytest.mark.asyncio
async def test_chain_cap_blocks_6th_bot_reply(tmp_path, caplog):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    channel = _channel()
    bot._bot_chain[channel.id] = BOT_CHAIN_LIMIT
    msg = _message(_author(ELARA_ID, True), "@ARCHETRON hi", channel)
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True) is False
    assert "chain cap" in caplog.text


@pytest.mark.asyncio
async def test_human_message_resets_chain(tmp_path):
    bot = _make_bot(tmp_path)
    channel = _channel(channel_id=222, name="neeraj-tempe")
    bot._bot_chain[channel.id] = BOT_CHAIN_LIMIT
    msg = _message(
        _author(NEERAJ_ID, False, "Neeraj"), "hello there", channel
    )
    await bot._on_message(msg)
    assert bot._bot_chain[channel.id] == 0


@pytest.mark.asyncio
async def test_unresolved_mention_text_triggers_a_reply(tmp_path, caplog):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    sent: list[str] = []

    async def rec_send(channel, text, members, **kwargs):
        sent.append(text)
        return True

    bot._send = rec_send
    channel = _channel(channel_id=333, name="neeraj-tempe")
    # "@ARCHETRON" as plain text, but no mention object attached:
    # before the 2026-11-05, 18:44 ET hang fix this vanished
    # silently into ambient; now the literal "@Name" text is
    # itself a trigger, so the bot answers.
    msg = _message(
        _author(NEERAJ_ID, False, "Neeraj"), "@ARCHETRON are you there?",
        channel, mentions=[],
    )
    caplog.set_level(logging.INFO)
    await bot._on_message(msg)
    assert sent == ["@Elara hello back"]
    assert "mention text triggered reply" in caplog.text
