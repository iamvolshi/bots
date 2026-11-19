"""The Book/Movie model switch: the subq + mercury sockets, the
register -> route config, and the connector's served_by + /models.

Stub HTTP only: aiohttp.ClientSession is replaced (monkeypatch) by a
fake that records url / json / headers. No live provider call, no key.
"""
import asyncio
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bot.model as m
from bot import connector as conn
from bot.config import ConfigError, register_route, route_for, load_config
from bot.connector import boot_connector, make_handler
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent

ENV_NAMES = (
    "MODEL_PROVIDER", "MODEL_NAME", "META_MODEL_API_KEY", "MODEL_API_KEY",
    "META_MODEL_API_URL", "OPENROUTER_API_KEY", "SUBQ_API_KEY", "SUBQ_MODEL",
    "SUBQ_BASE_URL", "INCEPTION_API_KEY", "MERCURY_MODEL", "INCEPTION_BASE_URL",
    "MOVIE_PROVIDER", "MOVIE_MODEL", "BOOK_PROVIDER", "BOOK_MODEL",
)


@pytest.fixture
def env(monkeypatch):
    """A clean model env: nothing from the machine or .env leaks in."""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


# -- the stub HTTP -----------------------------------------------------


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


def reply_on(route, **kw):
    return asyncio.run(m.generate_reply(
        provider=route.provider, model=route.model, api_key=route.api_key,
        meta_url=route.url, user_text="hi", system_prompt="voice", **kw,
    ))


# -- the two sockets ---------------------------------------------------


def test_subq_request_shape(env):
    env.setenv("SUBQ_API_KEY", "subq-test-key")
    env.setenv("SUBQ_MODEL", "subq-chat-test")
    seen = stub_http(env)
    assert reply_on(route_for("subq")) == "stub reply"
    call = seen[0]
    assert call["url"] == "https://api.subq.ai/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer subq-test-key"
    assert call["json"]["model"] == "subq-chat-test"
    assert "reasoning_effort" not in call["json"]  # Meta's field, never SubQ's
    assert [msg["role"] for msg in call["json"]["messages"]] == ["system", "user"]


def test_mercury_request_shape(env):
    env.setenv("INCEPTION_API_KEY", "inc-test-key")
    seen = stub_http(env)
    assert reply_on(route_for("mercury")) == "stub reply"
    call = seen[0]
    assert call["url"] == "https://api.inceptionlabs.ai/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer inc-test-key"
    assert call["json"]["model"] == "mercury-3"
    assert call["json"]["max_tokens"] == 4000  # reasoning tokens count inside the cap
    assert "reasoning_effort" not in call["json"]


def test_base_url_and_model_overrides(env):
    env.setenv("INCEPTION_API_KEY", "k")
    env.setenv("INCEPTION_BASE_URL", "http://stub.local/v1/")
    env.setenv("MERCURY_MODEL", "mercury-x")
    env.setenv("SUBQ_API_KEY", "k")
    env.setenv("SUBQ_BASE_URL", "http://subq.local/v1")
    r = route_for("mercury")
    assert (r.url, r.model) == ("http://stub.local/v1/chat/completions", "mercury-x")
    assert route_for("subq", "given-id").url == "http://subq.local/v1/chat/completions"


def test_meta_still_sends_reasoning_effort(env):
    env.setenv("META_MODEL_API_KEY", "meta-k")
    seen = stub_http(env)
    reply_on(route_for("meta"))
    assert seen[0]["json"]["reasoning_effort"] == "minimal"
    assert seen[0]["json"]["model"] == "muse-spark-1.3-contributor"


@pytest.mark.parametrize("provider", ["subq", "mercury"])
def test_http_error_is_a_model_error(env, provider):
    env.setenv("SUBQ_API_KEY", "k")
    env.setenv("SUBQ_MODEL", "id")
    env.setenv("INCEPTION_API_KEY", "k")
    stub_http(env, status=401, body={"error": "bad key"})
    with pytest.raises(m.ModelError, match="HTTP 401"):
        reply_on(route_for(provider))


def test_empty_reply_is_a_model_error(env):
    env.setenv("INCEPTION_API_KEY", "k")
    stub_http(env, body={"choices": [{"message": {"content": ""}}]})
    with pytest.raises(m.ModelError, match="empty"):
        reply_on(route_for("mercury"))


def test_unknown_provider_is_refused(env):
    with pytest.raises(ConfigError, match="must be one of meta, openrouter, subq, mercury"):
        route_for("openai")
    with pytest.raises(m.ModelError, match="unknown MODEL_PROVIDER"):
        asyncio.run(m.generate_reply(
            provider="openai", model="x", api_key="k", meta_url="", user_text="hi",
        ))


def test_missing_keys_fail_closed(env):
    with pytest.raises(ConfigError, match="INCEPTION_API_KEY not set"):
        route_for("mercury")
    env.setenv("SUBQ_MODEL", "id")
    with pytest.raises(ConfigError, match="SUBQ_API_KEY not set"):
        route_for("subq")
    with pytest.raises(ConfigError, match="META_MODEL_API_KEY not set"):
        route_for("meta")


def test_subq_model_is_never_guessed_and_snap_is_never_a_voice(env):
    env.setenv("SUBQ_API_KEY", "k")
    with pytest.raises(ConfigError, match="SUBQ_MODEL not set"):
        route_for("subq")
    for snap in ("subq-snap-preview", " SUBQ-Snap-Preview "):
        env.setenv("SUBQ_MODEL", snap)
        with pytest.raises(ConfigError, match="decision model"):
            route_for("subq")


def test_keys_never_show(env):
    env.setenv("INCEPTION_API_KEY", "secret-inc")
    r = route_for("mercury")
    assert "secret-inc" not in repr(r)
    assert r.public() == {"provider": "mercury", "model": "mercury-3"}


def test_bot_config_accepts_the_new_providers(env, tmp_path):
    env.setenv("DISCORD_TOKEN", "t")
    env.setenv("MODEL_PROVIDER", "mercury")
    env.setenv("INCEPTION_API_KEY", "k")
    cfg = load_config(env_path=tmp_path / ".env")
    assert (cfg.model_provider, cfg.model_name) == ("mercury", "mercury-3")
    assert cfg.meta_model_api_url.endswith("/chat/completions")


# -- the register map --------------------------------------------------


def test_movie_defaults_to_the_loops_spark_route(env):
    env.setenv("META_MODEL_API_KEY", "k")
    assert register_route("movie").public() == {"provider": "meta", "model": "muse-spark-1.3-contributor"}
    env.setenv("MODEL_PROVIDER", "mercury")  # the bot's route does not move Movie
    env.setenv("INCEPTION_API_KEY", "k")
    assert register_route("movie").provider == "meta"
    env.setenv("MOVIE_PROVIDER", "mercury")
    assert register_route("movie").provider == "mercury"


def test_missing_movie_config_is_a_typed_error(env):
    with pytest.raises(ConfigError, match="META_MODEL_API_KEY not set"):
        register_route("movie")


def test_book_has_no_default(env):
    env.setenv("META_MODEL_API_KEY", "k")
    env.setenv("INCEPTION_API_KEY", "k")
    with pytest.raises(ConfigError, match="BOOK_PROVIDER not set"):
        register_route("book")
    env.setenv("BOOK_PROVIDER", "meta")
    with pytest.raises(ConfigError, match="mercury or subq"):
        register_route("book")


def test_book_flips_between_mercury_and_subq_by_config(env):
    env.setenv("INCEPTION_API_KEY", "k")
    env.setenv("SUBQ_API_KEY", "k")
    env.setenv("BOOK_PROVIDER", "mercury")
    assert register_route("book").public() == {"provider": "mercury", "model": "mercury-3"}
    env.setenv("BOOK_PROVIDER", "subq")
    with pytest.raises(ConfigError, match="SUBQ_MODEL not set"):
        register_route("book")
    env.setenv("BOOK_MODEL", "subq-chat-id")
    assert register_route("book").public() == {"provider": "subq", "model": "subq-chat-id"}


def test_unknown_register_is_refused(env):
    with pytest.raises(ConfigError, match="register must be"):
        register_route("radio")


# -- the Frankenstein cartridge ----------------------------------------


def test_frankenstein_cartridge_has_both_voices():
    p = load_cartridge(REPO / "cartridges" / "frankenstein.json")
    assert p.name == "Frankenstein"
    assert p.voice_for("book") != p.voice_for("movie")
    assert "Shelley" in p.voice_for("book")
    assert p.voice_for(None) == p.system_prompt


def test_bad_register_prompts_are_refused(tmp_path):
    data = json.loads((REPO / "cartridges" / "frankenstein.json").read_text(encoding="utf-8"))
    data["register_prompts"] = {"book": ""}
    path = tmp_path / "f.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="register_prompts.book"):
        load_cartridge(path)


# -- the connector ------------------------------------------------------


@pytest.fixture
def frank(tmp_path, env):
    """A Frankenstein connector on the real config resolver, stub replies."""
    env.setenv("META_MODEL_API_KEY", "meta-k")
    env.setenv("INCEPTION_API_KEY", "inc-k")
    env.setenv("BOOK_PROVIDER", "mercury")
    seen = []

    def reply(route, user_text, history, voice, engine_context):
        seen.append((route.public(), voice))
        return f"{route.provider} says hi"

    persona = load_cartridge(REPO / "cartridges" / "frankenstein.json")
    c = boot_connector(persona, tmp_path / persona.slug, reply)
    server = conn.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield c, f"http://127.0.0.1:{server.server_address[1]}", seen, persona
    server.shutdown()
    server.server_close()


def call(base, path, body=None):
    req = urllib.request.Request(
        base + path, data=None if body is None else json.dumps(body).encode(),
        headers={"content-type": "application/json"},
        method="GET" if body is None else "POST",
    )
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_register_selects_route_and_voice_and_reports_served_by(frank):
    _c, base, seen, persona = frank
    st, movie = call(base, "/chat", {"message": "hi", "persona": "Frankenstein", "register": "movie"})
    assert st == 200
    assert movie["served_by"] == {"provider": "meta", "model": "muse-spark-1.3-contributor"}
    assert movie["engines"]["arche"]["reply"] == "meta says hi"
    st, book = call(base, "/chat", {"message": "hi", "persona": "Frankenstein", "register": "book"})
    assert st == 200
    assert book["served_by"] == {"provider": "mercury", "model": "mercury-3"}
    assert seen[0][1] == persona.voice_for("movie")
    assert seen[1][1] == persona.voice_for("book")


def test_unconfigured_book_is_503_and_records_nothing(frank, env):
    c, base, _seen, _p = frank
    env.delenv("BOOK_PROVIDER")
    st, body = call(base, "/chat", {"message": "hi", "persona": "Frankenstein", "register": "book"})
    assert st == 503
    assert "Book is not configured" in body["error"]
    assert "BOOK_PROVIDER not set" in body["missing_config"]
    assert c.loop.katie.entries() == []  # nothing recorded, no fallback to Movie


def test_models_status_is_the_live_map(frank, env):
    _c, base, _seen, _p = frank
    st, status = call(base, "/models")
    assert st == 200
    assert status["persona"] == "entity"
    assert status["registers"]["movie"] == {"provider": "meta", "model": "muse-spark-1.3-contributor"}
    assert status["registers"]["book"] == {"provider": "mercury", "model": "mercury-3"}
    assert status["register_voices"] == ["movie", "book", "young-frankenstein"]
    assert "inc-k" not in json.dumps(status) and "meta-k" not in json.dumps(status)
    env.setenv("BOOK_PROVIDER", "subq")
    st, status = call(base, "/models")
    assert "SUBQ_MODEL not set" in status["registers"]["book"]["error"]


def test_bad_register_and_persona_rule_unchanged(frank):
    _c, base, _seen, _p = frank
    assert call(base, "/chat", {"message": "hi", "persona": "Frankenstein", "register": "radio"})[0] == 400
    assert call(base, "/chat", {"message": "hi", "persona": "Frankenstein"})[0] == 400  # register required
    st, body = call(base, "/chat", {"message": "hi", "persona": "ARCHETRON", "register": "book"})
    assert st == 400 and body["known_personas"] == ["Frankenstein"]  # not a mask on this connector
