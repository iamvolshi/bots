"""Tests for Caveman — a full bot that talks like a caveman.

Run: python -m pytest tests/ -q
Covers the Mansplainer two-step (trifecta/service/mansplainer.py):
the plain host answer is composed first, then rendered through
MIT_TO_CAVEMAN at temperature 0.35 as a second model call. The
render changes voice only — never facts — and a PASS stays a
PASS, so the ambient gate still works.
"""
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.config import Config
from bot.model import ModelError
from bot.persona import load_cartridge
from bot.register import (
    REGISTER_PROMPTS,
    RENDER_MAX_TOKENS,
    RENDER_TEMPERATURE,
    render_register,
)

ROOT = Path(__file__).resolve().parent.parent
CAVEMAN_CARTRIDGE = ROOT / "cartridges" / "caveman.json"
ELARA_CARTRIDGE = ROOT / "cartridges" / "elara.json"
ARCHETRON_CARTRIDGE = ROOT / "cartridges" / "archetron.json"


def test_caveman_cartridge_loads():
    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    assert persona.name == "CAVEMAN"
    assert persona.command == "!caveman"
    assert persona.source == "flat-discord"
    assert persona.model_provider == "meta"
    assert persona.model_name == "muse-spark-1.3-contributor"
    assert persona.max_reply_chars == 600
    assert persona.ambient_channels == ("volvabard", "general")
    assert "Fire hot. Me like." in persona.system_prompt
    assert "Never break character" in persona.system_prompt


def test_caveman_cartridge_names_the_two_step():
    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    assert persona.register_render == "MIT_TO_CAVEMAN"
    assert persona.register_temperature == 0.35
    # The first call is plain English, never caveman voice.
    assert persona.plain_system_prompt
    assert "plainly" in persona.plain_system_prompt
    assert "No caveman speech" in persona.plain_system_prompt
    assert "PASS" in persona.plain_system_prompt


def test_other_personas_have_no_register_render():
    # ARCHETRON and Elara take the single call exactly as before.
    for path in (ELARA_CARTRIDGE, ARCHETRON_CARTRIDGE):
        persona = load_cartridge(path)
        assert persona.register_render == ""
        assert persona.plain_system_prompt == ""


def test_register_prompt_is_the_mansplainer_one():
    cfg = REGISTER_PROMPTS["MIT_TO_CAVEMAN"]
    assert cfg["name"] == "MIT → Caveman"
    assert "Dual-Register Linguistic Engine" in cfg["system"]
    assert "Never drop the essential truth" in cfg["system"]
    assert "Output ONLY the translated caveman text" in cfg["system"]
    assert "{text}" in cfg["wrap"]
    # The app translates at 0.35; the engine keeps its temperature.
    assert RENDER_TEMPERATURE == 0.35
    assert RENDER_MAX_TOKENS == 1024


def test_render_register_calls_the_model_at_035(monkeypatch):
    import bot.register as reg

    seen = {}

    async def fake_generate(*, user_text, system_prompt, temperature,
                            max_tokens, **kwargs):
        seen["user_text"] = user_text
        seen["system_prompt"] = system_prompt
        seen["temperature"] = temperature
        seen["max_tokens"] = max_tokens
        return "Rock big. Me fix."

    monkeypatch.setattr(reg, "generate_reply", fake_generate)
    out = asyncio.run(render_register(
        text="The server is down and I fixed it.",
        mode="MIT_TO_CAVEMAN",
        provider="meta", model="muse-spark-1.3-contributor",
        api_key="dummy", meta_url="",
    ))
    assert out == "Rock big. Me fix."
    assert seen["temperature"] == 0.35
    assert seen["max_tokens"] == 1024
    assert "Dual-Register Linguistic Engine" in seen["system_prompt"]
    assert "The server is down and I fixed it." in seen["user_text"]


def test_render_register_rejects_unknown_mode():
    with pytest.raises(ModelError, match="unknown register render mode"):
        asyncio.run(render_register(
            text="hi", mode="CAVEMAN_TO_MIT",
            provider="meta", model="muse-spark-1.3-contributor",
            api_key="dummy", meta_url="",
        ))


def test_render_register_rejects_empty_render(monkeypatch):
    import bot.register as reg

    async def fake_generate(**kwargs):
        return "   "

    monkeypatch.setattr(reg, "generate_reply", fake_generate)
    with pytest.raises(ModelError, match="came back empty"):
        asyncio.run(render_register(
            text="hi", mode="MIT_TO_CAVEMAN",
            provider="meta", model="muse-spark-1.3-contributor",
            api_key="dummy", meta_url="",
        ))


def test_model_payload_carries_temperature_and_max_tokens(monkeypatch):
    import bot.model as m

    seen = {}

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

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
            seen["json"] = json
            return FakeResp()

    monkeypatch.setattr(m.aiohttp, "ClientSession", FakeSession)
    asyncio.run(m.generate_reply(
        provider="meta", model="muse-spark-1.3-contributor",
        api_key="dummy", meta_url="", user_text="hi",
        temperature=0.35, max_tokens=1024,
    ))
    assert seen["json"]["temperature"] == 0.35
    assert seen["json"]["max_tokens"] == 1024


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
async def test_call_model_plain_first_then_caveman_render(monkeypatch, tmp_path):
    import bot.bot as bb

    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    bot = _make_bot(persona, tmp_path)
    calls = []

    async def fake_generate(*, user_text, system_prompt, **kwargs):
        calls.append({"user_text": user_text, "system_prompt": system_prompt})
        return "The server is down. I fixed it by restarting it."

    async def fake_render(*, text, mode, temperature, **kwargs):
        calls.append({"render_text": text, "mode": mode,
                      "temperature": temperature})
        return "Server down. Me fix. Me restart. It live."

    monkeypatch.setattr(bb, "generate_reply", fake_generate)
    monkeypatch.setattr(bb, "render_register", fake_render)
    out = await bot._call_model(
        user_text="Darren: is the server down?",
        system_prompt=persona.system_prompt,
    )
    assert out == "Server down. Me fix. Me restart. It live."
    # First call: the plain host prompt, never the caveman voice.
    assert len(calls) == 2
    assert calls[0]["system_prompt"] == persona.plain_system_prompt
    assert "Fire hot" not in calls[0]["system_prompt"]
    # Second call: the plain answer, rendered at 0.35.
    assert calls[1]["mode"] == "MIT_TO_CAVEMAN"
    assert calls[1]["temperature"] == 0.35
    assert calls[1]["render_text"] == (
        "The server is down. I fixed it by restarting it."
    )


@pytest.mark.asyncio
async def test_call_model_pass_is_not_rendered(monkeypatch, tmp_path):
    import bot.bot as bb

    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    bot = _make_bot(persona, tmp_path)
    rendered = []

    async def fake_generate(**kwargs):
        return "PASS"

    async def fake_render(**kwargs):
        rendered.append(True)
        return "PASS"

    monkeypatch.setattr(bb, "generate_reply", fake_generate)
    monkeypatch.setattr(bb, "render_register", fake_render)
    out = await bot._call_model(user_text="room talk")
    assert out == "PASS"
    assert rendered == []


@pytest.mark.asyncio
async def test_call_model_render_failure_falls_back_to_plain(
    monkeypatch, tmp_path
):
    import bot.bot as bb

    persona = load_cartridge(CAVEMAN_CARTRIDGE)
    bot = _make_bot(persona, tmp_path)

    async def fake_generate(**kwargs):
        return "The server is down. I fixed it."

    async def fake_render(**kwargs):
        raise ModelError("render down")

    monkeypatch.setattr(bb, "generate_reply", fake_generate)
    monkeypatch.setattr(bb, "render_register", fake_render)
    out = await bot._call_model(user_text="is the server down?")
    # A plain reply beats silence when the render fails.
    assert out == "The server is down. I fixed it."


@pytest.mark.asyncio
async def test_call_model_single_call_for_other_personas(monkeypatch, tmp_path):
    import bot.bot as bb

    persona = load_cartridge(ELARA_CARTRIDGE)
    bot = _make_bot(persona, tmp_path)
    calls = []

    async def fake_generate(*, system_prompt, **kwargs):
        calls.append(system_prompt)
        return "Evening."

    async def fake_render(**kwargs):
        raise AssertionError("Elara must never render")

    monkeypatch.setattr(bb, "generate_reply", fake_generate)
    monkeypatch.setattr(bb, "render_register", fake_render)
    out = await bot._call_model(
        user_text="hi", system_prompt=persona.system_prompt
    )
    assert out == "Evening."
    assert len(calls) == 1
    assert calls[0] == persona.system_prompt
