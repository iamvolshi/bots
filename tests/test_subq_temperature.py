"""Temperature per provider: SubQ Savant accepts only 1 (live HTTP 400,
2026-11-18); every other provider keeps 0.7.

Stub HTTP only: aiohttp.ClientSession is replaced by a fake that records
the payload. No live call, no real key, no real model id.
"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bot.model as m


def stub_http(monkeypatch):
    seen = []

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": "stub reply"}}]}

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
            seen.append(json)
            return FakeResp()

    monkeypatch.setattr(m.aiohttp, "ClientSession", FakeSession)
    return seen


def payload_for(monkeypatch, provider):
    seen = stub_http(monkeypatch)
    assert asyncio.run(m.generate_reply(
        provider=provider, model="stub-model-id", api_key="stub-key",
        meta_url="", user_text="hi", system_prompt="voice",
    )) == "stub reply"
    return seen[0]


def test_subq_sends_temperature_integer_1(monkeypatch):
    t = payload_for(monkeypatch, "subq")["temperature"]
    assert t == 1 and type(t) is int  # the integer 1, not 1.0


@pytest.mark.parametrize("provider", ["openrouter", "meta", "mercury", "nvidia"])
def test_other_providers_keep_temperature_0_7(monkeypatch, provider):
    assert payload_for(monkeypatch, provider)["temperature"] == 0.7


def test_subq_max_tokens_unchanged(monkeypatch):
    assert payload_for(monkeypatch, "subq")["max_tokens"] == m.DEFAULT_MAX_TOKENS
