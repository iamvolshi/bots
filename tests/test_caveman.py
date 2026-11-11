"""Tests for Caveman — a full bot that talks like a caveman.

Run: python -m pytest tests/ -q
Simple version (Darren, 2026-11-05: the two-step was too
complicated): one model call, and the cartridge's system_prompt
is the caveman register, so the model answers in caveman voice.
No second call, no render step.
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.config import Config
from bot.persona import load_cartridge

ROOT = Path(__file__).resolve().parent.parent
CAVEMAN_CARTRIDGE = ROOT / "cartridges" / "caveman.json"


def test_caveman_cartridge_loads():
    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    assert persona.name == "CAVEMAN"
    assert persona.command == "!caveman"
    assert persona.source == "flat-discord"
    assert persona.model_provider == "meta"
    assert persona.model_name == "muse-spark-1.3-contributor"
    assert persona.max_reply_chars == 600
    assert persona.ambient_channels == ("volvabard", "general")


def test_caveman_system_prompt_is_caveman_register():
    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    assert "Stone heavy. Stick long. Water cold." in persona.system_prompt
    assert "Never break character" in persona.system_prompt
    assert "Short bursts" in persona.system_prompt
    assert "Simple words" in persona.system_prompt
    assert "Present tense" in persona.system_prompt


def test_no_two_step_fields_on_any_persona():
    # The Mansplainer two-step is gone: no cartridge carries
    # register fields any more, and the loader has no such fields.
    for path in sorted((ROOT / "cartridges").glob("*.json")):
        persona = load_cartridge(path)
        assert not hasattr(persona, "register_render")
        assert not hasattr(persona, "plain_system_prompt")


def test_no_register_module():
    import importlib.util

    assert importlib.util.find_spec("bot.register") is None


def _make_bot(persona, tmp_path):
    from bot.bot import VolshiBot
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / persona.slug)
    loop.boot()
    return VolshiBot(
        Config(
            discord_token="dummy",
            model_provider="meta",
            model_name="muse-spark-1.3-contributor",
            model_api_key="dummy",
            meta_model_api_url="https://api.meta.ai/v1/chat/completions",
        ),
        persona,
        logging.getLogger("test"),
        engines=loop,
    )


@pytest.mark.asyncio
async def test_call_model_is_one_call_in_caveman_voice(monkeypatch, tmp_path):
    import bot.bot as bb

    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    bot = _make_bot(persona, tmp_path)
    calls = []

    async def fake_generate(*, user_text, system_prompt, **kwargs):
        calls.append({"user_text": user_text, "system_prompt": system_prompt})
        return "Server down. Me fix. Me restart. It live."

    monkeypatch.setattr(bb, "generate_reply", fake_generate)
    out = await bot._call_model(
        user_text="Darren: is the server down?",
        system_prompt=persona.system_prompt,
    )
    assert out == "Server down. Me fix. Me restart. It live."
    # One call, and it went out with the caveman system prompt.
    assert len(calls) == 1
    assert calls[0]["system_prompt"] == persona.system_prompt
    assert "Stone heavy. Stick long. Water cold." in calls[0]["system_prompt"]
    assert "Darren: is the server down?" in calls[0]["user_text"]
