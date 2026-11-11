"""Stop-word tests (Darren, 2026-11-05 evening: "shut up", "or Hush").

Live 20:28 ET, the bots looped after Darren said "stop" three
times — "stop" only resets the bot-to-bot chain, so it fed the
loop instead of stopping it. The real stop words are "shut up"
and "hush": a human saying either in a channel shushes the bot
in that channel — no reply to that message, no bot-to-bot reply,
no ambient reply, no room starter — until a human speaks again.
Only a human can shush it; a bot saying it does nothing.
No token, no network, no Discord connection.
"""
import logging
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.bot import BOT_CHAIN_LIMIT, VolshiBot, is_stop_word
from bot.config import Config
from bot.engines import EngineLoop
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent
CARTRIDGE = REPO / "cartridges" / "archetron.json"
ELARA_ID = 1567844654722846760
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


def _author(user_id, is_bot, name="Darren"):
    return SimpleNamespace(
        id=user_id, bot=is_bot, display_name=name, name=name.lower()
    )


def _channel(channel_id=111, name="neeraj-tempe"):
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


def test_is_stop_word():
    assert is_stop_word("shut up") is True
    assert is_stop_word("SHUT UP!") is True
    assert is_stop_word("please shut up") is True
    assert is_stop_word("@ARCHETRON shut up") is True
    assert is_stop_word("Hush") is True
    assert is_stop_word("hush.") is True
    assert is_stop_word("please hush") is True
    assert is_stop_word("shutup") is False
    assert is_stop_word("stop") is False
    assert is_stop_word("STOP") is False
    assert is_stop_word("hello") is False
    assert is_stop_word("") is False


@pytest.mark.asyncio
async def test_human_shut_up_shushes_channel(tmp_path):
    bot = _make_bot(tmp_path)
    channel = _channel()
    msg = _message(_author(DARREN_ID, False), "shut up", channel)
    await bot._on_message(msg)
    assert channel.id in bot._shushed
    assert bot._bot_chain[channel.id] == BOT_CHAIN_LIMIT


@pytest.mark.asyncio
async def test_human_hush_shushes_channel(tmp_path):
    bot = _make_bot(tmp_path)
    channel = _channel()
    msg = _message(_author(DARREN_ID, False), "Hush", channel)
    await bot._on_message(msg)
    assert channel.id in bot._shushed


@pytest.mark.asyncio
async def test_stop_alone_does_not_shush(tmp_path):
    bot = _make_bot(tmp_path)
    channel = _channel()
    msg = _message(_author(DARREN_ID, False), "STOP", channel)
    await bot._on_message(msg)
    assert channel.id not in bot._shushed


@pytest.mark.asyncio
async def test_bot_reply_dropped_while_shushed(tmp_path, caplog):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    channel = _channel()
    bot._shushed.add(channel.id)
    bot._bot_chain[channel.id] = BOT_CHAIN_LIMIT
    msg = _message(_author(ELARA_ID, True, "Elara"), "@ARCHETRON hi", channel)
    assert await bot._reply_to(msg, "@ARCHETRON hi", False, True) is False
    assert "shushed" in caplog.text


@pytest.mark.asyncio
async def test_bot_cannot_shush_it(tmp_path):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    channel = _channel()
    msg = _message(
        _author(ELARA_ID, True, "Elara"), "@ARCHETRON shut up", channel
    )
    await bot._on_message(msg)
    assert channel.id not in bot._shushed


@pytest.mark.asyncio
async def test_human_speaking_again_lifts_shush_and_bot_replies(tmp_path):
    bot = _make_bot(tmp_path)
    _stub_model(bot)
    channel = _channel()
    await bot._on_message(
        _message(_author(DARREN_ID, False), "shut up", channel)
    )
    assert channel.id in bot._shushed
    msg = _message(
        _author(DARREN_ID, False), "@ARCHETRON talk to Elara", channel
    )
    await bot._on_message(msg)
    assert channel.id not in bot._shushed
    # A human reply does not itself grow the bot chain — the chain
    # counts bot-to-bot replies only — but the bot did answer.
    assert bot._bot_chain[channel.id] == 0
    assert bot._last_author_is_me[channel.id] is True


@pytest.mark.asyncio
async def test_starter_skips_shushed_channel(tmp_path):
    bot = _make_bot(tmp_path)
    channel = _channel(channel_id=444, name="volvabard")
    bot._ambient_channel_ids.add(channel.id)
    bot._last_message[channel.id] = time.monotonic() - 5 * 3600
    bot.get_channel = lambda channel_id: channel

    async def fake_call_model(*args, **kwargs):
        return "The room has been quiet."

    bot._call_model = fake_call_model
    sent: list = []

    async def fake_send(ch, text, members, **kwargs):
        sent.append(text)
        return True

    bot._send = fake_send
    bot._shushed.add(channel.id)
    await bot._starter_loop.coro(bot)
    assert sent == []
    bot._shushed.discard(channel.id)
    await bot._starter_loop.coro(bot)
    assert len(sent) == 1
