"""Watchdog tests (bug b): the bot must not die silently.

A dead gateway, a failed send, or an exploding handler used to
mean silence — no error anywhere. Now the client has gateway
lifecycle handlers, a heartbeat loop, and try/except around
on_message and _send. No token, no network, no Discord connection.
"""
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from discord.ext import tasks

from bot.bot import VolshiBot
from bot.config import Config
from bot.engines import EngineLoop
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent
CARTRIDGE = REPO / "cartridges" / "archetron.json"


def _make_bot(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    return VolshiBot(
        Config(discord_token="x", model_api_key="x"),
        load_cartridge(CARTRIDGE),
        logging.getLogger("test"),
        engines=loop,
    )


def test_watchdog_handlers_exist(tmp_path):
    bot = _make_bot(tmp_path)
    for name in ("on_error", "on_disconnect", "on_resumed", "on_connect"):
        assert callable(getattr(bot, name)), f"missing handler {name}"
    assert isinstance(bot._heartbeat_loop, tasks.Loop)
    assert bot._heartbeat_loop.minutes == 10


@pytest.mark.asyncio
async def test_lifecycle_handlers_do_not_raise(tmp_path):
    bot = _make_bot(tmp_path)
    await bot.on_connect()
    await bot.on_disconnect()
    await bot.on_resumed()
    await bot.on_error("on_message")


@pytest.mark.asyncio
async def test_on_message_swallows_handler_failure(tmp_path, caplog):
    bot = _make_bot(tmp_path)

    async def boom(message):
        raise RuntimeError("handler exploded")

    bot._on_message = boom
    # Must not raise: the next message still gets handled.
    await bot.on_message(SimpleNamespace(id=999))
    assert "on_message failed" in caplog.text


@pytest.mark.asyncio
async def test_send_failure_returns_false_not_raise(tmp_path):
    bot = _make_bot(tmp_path)

    class BrokenChannel:
        async def send(self, *args, **kwargs):
            raise RuntimeError("gateway down")

    # The reply delay is not what this test is about: skip the
    # 5-second wait so the suite stays fast.
    async def no_delay(since=None):
        return None

    bot._wait_reply_delay = no_delay
    assert await bot._send(BrokenChannel(), "hello @Elara", []) is False


@pytest.mark.asyncio
async def test_exit_append_records_session(tmp_path):
    # VolshiBot.close() calls exit_append() on shutdown; the engine
    # half (append a session record, once) is tested here without a
    # live connection. close() itself needs a running client.
    bot = _make_bot(tmp_path)
    record = bot._engines.exit_append("test shutdown")
    assert record.subject == "session"
    assert record.reason == "test shutdown"
    sessions = bot._engines.katie.sessions()
    assert len(sessions) == 1
