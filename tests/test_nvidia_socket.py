"""The nvidia socket: route, request shape, overrides, fail-closed config.

Stub HTTP only: aiohttp.ClientSession is replaced by a fake that records
url / json / headers. No live provider call, no real key, no real model id.
"""
import asyncio
import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bot.model as m
from bot.config import PROVIDERS, ConfigError, load_config, route_for

ENV_NAMES = (
    "MODEL_PROVIDER", "MODEL_NAME", "META_MODEL_API_KEY", "MODEL_API_KEY",
    "NVIDIA_API_KEY", "NVIDIA_MODEL", "NVIDIA_BASE_URL",
)
STUB_ID = "stub-nvidia-model-id"  # a test double, not a real model id


@pytest.fixture
def env(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def stub_http(monkeypatch, status=200, body=None):
    seen = []

    class FakeResp:
        def __init__(self):
            self.status = status

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return body if body is not None else {"choices": [{"message": {"content": "stub reply"}}]}

        async def text(self):
            return json.dumps(body or {"error": "stub"})

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            seen.append({"url": url, "json": json, "headers": headers})
            return FakeResp()

    monkeypatch.setattr(m.aiohttp, "ClientSession", FakeSession)
    return seen


def reply_on(route):
    return asyncio.run(m.generate_reply(
        provider=route.provider, model=route.model, api_key=route.api_key,
        meta_url=route.url, user_text="hi", system_prompt="voice",
    ))


def test_nvidia_is_a_provider():
    assert "nvidia" in PROVIDERS


def test_nvidia_request_shape(env):
    env.setenv("NVIDIA_API_KEY", "nv-test-key")
    env.setenv("NVIDIA_MODEL", STUB_ID)
    seen = stub_http(env)
    assert reply_on(route_for("nvidia")) == "stub reply"
    call = seen[0]
    assert call["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert call["headers"] == {"Authorization": "Bearer nv-test-key", "Content-Type": "application/json"}
    assert set(call["json"]) == {"model", "messages", "max_tokens", "temperature"}
    assert call["json"]["model"] == STUB_ID
    assert call["json"]["max_tokens"] == 4000
    assert call["json"]["temperature"] == 0.7
    assert "reasoning_effort" not in call["json"]
    assert [msg["role"] for msg in call["json"]["messages"]] == ["system", "user"]


def test_nvidia_default_url_when_route_has_none(env):
    seen = stub_http(env)
    asyncio.run(m.generate_reply(
        provider="nvidia", model=STUB_ID, api_key="k", meta_url="", user_text="hi",
    ))
    assert seen[0]["url"] == m.NVIDIA_URL == "https://integrate.api.nvidia.com/v1/chat/completions"


def test_nvidia_overrides(env):
    env.setenv("NVIDIA_API_KEY", "k")
    env.setenv("NVIDIA_MODEL", "env-model-id")
    env.setenv("NVIDIA_BASE_URL", "http://nvidia.stub/v1/")
    r = route_for("nvidia")
    assert (r.url, r.model) == ("http://nvidia.stub/v1/chat/completions", "env-model-id")
    assert route_for("nvidia", "passed-model-id").model == "passed-model-id"


def test_missing_nvidia_key_fails_closed(env):
    env.setenv("NVIDIA_MODEL", STUB_ID)
    with pytest.raises(ConfigError, match="NVIDIA_API_KEY not set"):
        route_for("nvidia")


def test_nvidia_model_is_never_guessed(env):
    env.setenv("NVIDIA_API_KEY", "k")
    with pytest.raises(ConfigError, match="NVIDIA_MODEL not set.*build.nvidia.com.*none is guessed"):
        route_for("nvidia")


def test_nvidia_http_error_and_empty_reply(env):
    env.setenv("NVIDIA_API_KEY", "k")
    env.setenv("NVIDIA_MODEL", STUB_ID)
    stub_http(env, status=401, body={"error": "bad key"})
    with pytest.raises(m.ModelError, match="HTTP 401"):
        reply_on(route_for("nvidia"))
    stub_http(env, body={"choices": [{"message": {"content": ""}}]})
    with pytest.raises(m.ModelError, match="empty"):
        reply_on(route_for("nvidia"))


def test_nvidia_reasoning_fallback(env):
    env.setenv("NVIDIA_API_KEY", "k")
    env.setenv("NVIDIA_MODEL", STUB_ID)
    stub_http(env, body={"choices": [{"message": {"content": None, "reasoning_content": "thought reply"}}]})
    assert reply_on(route_for("nvidia")) == "thought reply"


def test_nvidia_key_never_shows(env, caplog):
    env.setenv("NVIDIA_API_KEY", "nv-secret-value")
    env.setenv("NVIDIA_MODEL", STUB_ID)
    caplog.set_level(logging.DEBUG)
    r = route_for("nvidia")
    assert "nv-secret-value" not in repr(r)
    assert r.public() == {"provider": "nvidia", "model": STUB_ID}
    stub_http(env, status=500, body={"error": "boom"})
    with pytest.raises(m.ModelError) as err:
        reply_on(r)
    assert "nv-secret-value" not in str(err.value)
    assert "nv-secret-value" not in caplog.text
    env.delenv("NVIDIA_MODEL")
    with pytest.raises(ConfigError) as cfg_err:
        route_for("nvidia")
    assert "nv-secret-value" not in str(cfg_err.value)


def test_load_config_accepts_nvidia(env, tmp_path):
    env.setenv("DISCORD_TOKEN", "t")
    env.setenv("MODEL_PROVIDER", "nvidia")
    env.setenv("NVIDIA_API_KEY", "k")
    env.setenv("NVIDIA_MODEL", STUB_ID)
    cfg = load_config(env_path=tmp_path / ".env")
    assert (cfg.model_provider, cfg.model_name) == ("nvidia", STUB_ID)
    assert cfg.meta_model_api_url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert "k" != cfg.model_name and "NVIDIA" not in repr(cfg)


def test_load_config_nvidia_without_model_fails(env, tmp_path):
    env.setenv("DISCORD_TOKEN", "t")
    env.setenv("MODEL_PROVIDER", "nvidia")
    env.setenv("NVIDIA_API_KEY", "k")
    with pytest.raises(ConfigError, match="NVIDIA_MODEL not set"):
        load_config(env_path=tmp_path / ".env")
