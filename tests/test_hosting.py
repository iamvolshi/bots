"""Hosting seam: bind/port from env, the Host rule in both bind modes,
GET /health, and the Origin rule at a public Host. Stub model, tmp data."""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import connector as conn
from bot import hosting
from bot.config import Route
from bot.connector import boot_connector, make_handler
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent
NETLIFY = "https://hackenstein.netlify.app"
PUBLIC_HOST = "hackenstein-connector.onrender.com"


@pytest.fixture
def env(monkeypatch):
    for name in ("CONNECTOR_HOST", "CONNECTOR_PORT", "PORT", "CONNECTOR_ALLOW_ORIGINS"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


# -- bind / port resolution ----------------------------------------------


def test_defaults_are_loopback_8787(env):
    assert hosting.bind_host() == "127.0.0.1"
    assert hosting.bind_port() == 8787


def test_connector_port_is_the_fallback(env):
    env.setenv("CONNECTOR_PORT", "9123")
    assert hosting.bind_port() == 9123


def test_port_wins_over_connector_port(env):
    env.setenv("CONNECTOR_PORT", "9123")
    env.setenv("PORT", "10000")
    assert hosting.bind_port() == 10000


def test_bad_port_names_the_variable(env):
    env.setenv("PORT", "ten")
    with pytest.raises(ValueError, match="PORT must be a port number"):
        hosting.bind_port()
    env.setenv("PORT", "70000")
    with pytest.raises(ValueError, match="0-65535"):
        hosting.bind_port()


def test_host_from_env(env):
    env.setenv("CONNECTOR_HOST", "0.0.0.0")
    assert hosting.bind_host() == "0.0.0.0"


def test_display_url_is_the_real_bind():
    assert hosting.display_url("0.0.0.0", 10000) == "http://0.0.0.0:10000"
    assert hosting.display_url("::1", 8787) == "http://[::1]:8787"


# -- the Host rule -------------------------------------------------------


def test_host_rule_loopback_bind():
    for ok in ("127.0.0.1:8787", "localhost", "localhost:5173"):
        assert hosting.host_allowed(ok, "127.0.0.1")
    for bad in (PUBLIC_HOST, "evil.example:8787", None, "127.0.0.1.evil.example"):
        assert not hosting.host_allowed(bad, "127.0.0.1")


def test_host_rule_public_bind():
    for any_host in (PUBLIC_HOST, "10.0.0.5:10000", "127.0.0.1:10000", None):
        assert hosting.host_allowed(any_host, "0.0.0.0")


# -- over HTTP -----------------------------------------------------------


def fake_reply(route, user_text, history, voice, engine_context):
    return "stub reply"


def serve(tmp_path, bound_to):
    persona = load_cartridge(REPO / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="secret-key-value", url="")
    c = boot_connector(persona, tmp_path / persona.slug, fake_reply, resolve=lambda mask, r: route)
    # Listen on loopback in tests; `bound_to` picks the Host rule the
    # handler applies, as main() passes the real bind address.
    server = conn.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c, bound_to))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return c, server, f"http://127.0.0.1:{server.server_address[1]}"


def raw(base, path, method="GET", data=None, headers=None):
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


@pytest.fixture
def public(tmp_path, env):
    env.setenv("CONNECTOR_ALLOW_ORIGINS", NETLIFY)
    c, server, base = serve(tmp_path, "0.0.0.0")
    yield c, base
    server.shutdown()
    server.server_close()


def test_health_is_200_with_no_secrets(public):
    c, base = public
    status, _, body = raw(base, "/health", headers={"Host": PUBLIC_HOST})
    data = json.loads(body)
    assert status == 200
    assert data == {"ok": True, "personas": ["frankenstein"]}
    text = body.decode()
    assert "secret-key-value" not in text and "stub-model" not in text
    assert c.loop.katie.entries() == []


def test_health_answers_while_a_call_holds_the_lock(public):
    c, base = public
    with c.lock:
        status, _, _ = raw(base, "/health", headers={"Host": PUBLIC_HOST})
    assert status == 200


def test_allowed_origin_at_public_host_is_served(public):
    _c, base = public
    h = {"Host": PUBLIC_HOST, "Origin": NETLIFY}
    status, headers, _ = raw(base, "/chat", "OPTIONS", headers={**h, "Access-Control-Request-Method": "POST"})
    assert status == 204 and headers["Access-Control-Allow-Origin"] == NETLIFY
    status, headers, body = raw(
        base, "/chat", "POST",
        json.dumps({"message": "hi", "persona": "Frankenstein", "register": "movie"}).encode(),
        {**h, "content-type": "application/json"},
    )
    turn = json.loads(body)
    assert status == 200 and headers["Access-Control-Allow-Origin"] == NETLIFY
    assert turn["served_by"] == {"provider": "stub", "model": "stub-model"}


def test_other_browser_origin_at_public_host_is_refused(public):
    c, base = public
    h = {"Host": PUBLIC_HOST, "Origin": "https://evil.example"}
    assert raw(base, "/chat", "OPTIONS", headers=h)[0] == 403
    status, headers, body = raw(base, "/chat", "POST", b'{"message": "spend"}', {**h, "content-type": "text/plain"})
    assert status == 403 and "Access-Control-Allow-Origin" not in headers
    assert "origin not allowed" in json.loads(body)["error"]
    assert c.loop.katie.entries() == []


def test_no_origin_at_public_host_is_served(public):
    _c, base = public
    status, _, body = raw(base, "/models", headers={"Host": PUBLIC_HOST})
    assert status == 200 and json.loads(body)["personas"] == ["Frankenstein"]


def test_loopback_bind_still_refuses_a_public_host(tmp_path, env):
    _c, server, base = serve(tmp_path, "127.0.0.1")
    try:
        assert raw(base, "/health", headers={"Host": PUBLIC_HOST})[0] == 403
        assert raw(base, "/health")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_main_refuses_a_bad_port(tmp_path, env):
    env.setenv("CARTRIDGE", str(REPO / "cartridges" / "frankenstein.json"))
    env.setenv("DATA_DIR", str(tmp_path))
    env.setenv("PORT", "not-a-port")
    env.setattr(conn, "load_dotenv", lambda _p: None)
    assert conn.main([]) == 2
