"""One entity, three masks: Frankenstein, Elara and ARCHETRON on ONE loop.

Darren: "Persona is just what mask you prefer to talk to the entity with.
The entity holds the record. It's all shared everything."

Real loop on a tmp data dir, real HTTP on 127.0.0.1, stub model replies
(test doubles: no network, no real key, no real model id).
"""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import connector as conn
from bot import masks as mask_seam
from bot.config import ConfigError, Route, load_config
from bot.connector import boot_connector, make_handler

REPO = Path(__file__).resolve().parent.parent
MASKS = mask_seam.load_masks(REPO / "cartridges")
SLUGS = ["frankenstein", "elara", "archetron"]
NAMES = ["Frankenstein", "Elara", "ARCHETRON"]

ROUTE_ENV = (
    "MODEL_PROVIDER", "MODEL_NAME", "META_MODEL_API_KEY", "MODEL_API_KEY",
    "MOVIE_PROVIDER", "MOVIE_MODEL", "BOOK_PROVIDER", "BOOK_MODEL",
    "ELARA_PROVIDER", "ELARA_MODEL", "ARCHETRON_PROVIDER", "ARCHETRON_MODEL",
    "INCEPTION_API_KEY", "MERCURY_MODEL", "SUBQ_API_KEY", "SUBQ_MODEL",
    "NVIDIA_API_KEY", "NVIDIA_MODEL", "OPENROUTER_API_KEY",
)


@pytest.fixture
def env(monkeypatch):
    for name in ROUTE_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def stub_resolve(mask, register):
    """A test double: one stub route per mask (and per register)."""
    tag = f"{mask.slug}-{register}" if register else mask.slug
    return Route(provider=f"stub-{tag}", model=f"stub-model-{tag}", api_key="stub-key", url="")


class Recorder:
    """A test double for the model call: records what each turn sent."""

    def __init__(self, reply="stub reply"):
        self.calls = []
        self.reply = reply

    def __call__(self, route, user_text, history, voice, engine_context):
        self.calls.append({"route": route.public(), "voice": voice, "context": engine_context})
        return self.reply(route) if callable(self.reply) else self.reply


def serve(tmp_path, reply_fn, resolve=stub_resolve):
    c = boot_connector(MASKS, tmp_path / mask_seam.ENTITY_DIR, reply_fn, resolve=resolve)
    server = conn.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return c, server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def entity(tmp_path, env):
    rec = Recorder()
    c, server, base = serve(tmp_path, rec)
    yield c, base, rec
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


def chat(base, persona, message="hi", register=None):
    body = {"message": message, "persona": persona}
    if register:
        body["register"] = register
    return call(base, "/chat", body)


# -- three masks, one loop -------------------------------------------------


def test_loads_the_three_masks():
    assert [m.name for m in MASKS] == NAMES
    assert [m.slug for m in MASKS] == SLUGS


def test_all_three_masks_chat_on_one_loop_voice_and_route_follow_the_mask(entity):
    c, base, rec = entity
    for persona, register in (("Frankenstein", "movie"), ("Frankenstein", "book"), ("Elara", None), ("ARCHETRON", None)):
        st, turn = chat(base, persona, register=register)
        assert st == 200, turn
        tag = f"{persona.lower()}-{register}" if register else persona.lower()
        assert turn["served_by"] == {"provider": f"stub-{tag}", "model": f"stub-model-{tag}"}
    by_name = {m.name: m for m in MASKS}
    assert [call_["voice"] for call_ in rec.calls] == [
        by_name["Frankenstein"].voice_for("movie"),
        by_name["Frankenstein"].voice_for("book"),
        by_name["Elara"].system_prompt,
        by_name["ARCHETRON"].system_prompt,
    ]
    # The engine context names the turn's mask, not a booted one.
    assert "Elara" in rec.calls[2]["context"]
    assert "ARCHETRON" in rec.calls[3]["context"]
    assert c.loop.katie.kid is not None  # one kernel


def test_max_reply_chars_follow_the_mask(tmp_path, env):
    long_reply = "x" * 5000
    c, server, base = serve(tmp_path, Recorder(long_reply))
    try:
        sizes = {m.name: m.max_reply_chars for m in MASKS}
        for persona, register in (("Frankenstein", "movie"), ("Elara", None), ("ARCHETRON", None)):
            _, turn = chat(base, persona, register=register)
            assert len(turn["engines"]["arche"]["reply"]) == sizes[persona]
        assert len({*sizes.values()}) == 3  # the three caps really differ
    finally:
        server.shutdown()
        server.server_close()


def test_persona_is_required_and_unknown_masks_are_refused(entity):
    c, base, _ = entity
    st, body = call(base, "/chat", {"message": "hi"})
    assert st == 400 and body["known_personas"] == NAMES
    st, body = chat(base, "Igor")
    assert st == 400 and body["known_personas"] == NAMES
    assert all(n in body["error"] for n in NAMES)
    assert c.loop.katie.entries() == []


def test_register_is_frankenstein_only(entity):
    c, base, _ = entity
    for persona in ("Elara", "ARCHETRON"):
        st, body = chat(base, persona, register="book")
        assert st == 400
        assert body["error"] == f"register is Frankenstein only; {persona} has none"
    st, body = chat(base, "Frankenstein")  # Frankenstein needs one
    assert st == 400
    st, _ = chat(base, "Frankenstein", register="radio")
    assert st == 400
    assert c.loop.katie.entries() == []


# -- per-mask routes (real config resolver) -------------------------------


def test_unconfigured_mask_is_503_and_records_nothing(tmp_path, env):
    rec = Recorder()
    c, server, base = serve(tmp_path, rec, resolve=mask_seam.mask_route)
    try:
        st, body = chat(base, "Elara")
        assert st == 503
        assert "ELARA_PROVIDER not set" in body["missing_config"] and body["persona"] == "Elara"
        env.setenv("ARCHETRON_PROVIDER", "nvidia")
        st, body = chat(base, "ARCHETRON")
        assert st == 503 and "NVIDIA_MODEL not set" in body["missing_config"]
        env.setenv("NVIDIA_MODEL", "stub-nvidia-id")
        st, body = chat(base, "ARCHETRON")
        assert st == 503 and "NVIDIA_API_KEY not set" in body["missing_config"]
        # No fallback to another mask's route: Movie is configured, Elara still refuses.
        env.setenv("META_MODEL_API_KEY", "stub-meta-key")
        assert chat(base, "Frankenstein", register="movie")[0] == 200
        assert chat(base, "Elara")[0] == 503
        assert len(c.loop.katie.entries()) == 2  # only the Movie turn
        assert len(rec.calls) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_mask_route_reads_its_own_env(env):
    elara = next(m for m in MASKS if m.name == "Elara")
    env.setenv("ELARA_PROVIDER", "subq")
    env.setenv("ELARA_MODEL", "stub-subq-id")
    env.setenv("SUBQ_API_KEY", "stub-subq-key")
    assert mask_seam.mask_route(elara, None).public() == {"provider": "subq", "model": "stub-subq-id"}
    frank = next(m for m in MASKS if m.name == "Frankenstein")
    with pytest.raises(ConfigError, match="needs a register"):
        mask_seam.mask_route(frank, None)


# -- one shared record ---------------------------------------------------------


def test_turns_from_all_three_masks_share_one_record(entity):
    c, base, _ = entity
    chat(base, "Frankenstein", "from the creature", register="movie")
    chat(base, "Elara", "from the singer")
    chat(base, "ARCHETRON", "from the machine")
    st, entries = call(base, "/entries")
    assert st == 200 and len(entries) == 6
    assert {e["kid"] for e in entries} == {1}  # one kernel
    replies = [e["evidence"] for e in entries if e["reason"].startswith("assistant")]
    assert replies == NAMES  # each reply recorded under its own mask
    _, chain = call(base, "/chain?kid=1&subject=turn")
    assert [e["id"] for e in chain] == [e["id"] for e in entries]
    records = [call(base, f"/record/{slug}") for slug in SLUGS]
    assert all(st == 200 for st, _ in records)
    fields = [r["fields"] for _, r in records]
    assert fields[0] == fields[1] == fields[2]  # the same record for every mask
    st, body = call(base, "/record/igor")
    assert st == 404 and body["served_accounts"] == SLUGS


# -- THE PROOF: one ELLE ----------------------------------------------------------


def test_a_lesson_learned_under_one_mask_is_injected_under_another(entity):
    _c, base, rec = entity
    st, turn = chat(base, "Elara", "I love thunderstorms at night")
    assert st == 200
    lesson = turn["engines"]["elle_promoted"]
    assert lesson is not None and lesson["detail"].endswith("loves thunderstorms at night")
    st, turn = chat(base, "ARCHETRON", "what do you know about me?")
    assert st == 200
    assert lesson in turn["engines"]["lessons_in_prompt"]["injected"]
    # The other mask's model really saw it: ELLE carried it, not the models.
    assert lesson["detail"] in rec.calls[-1]["context"]
    st, turn = chat(base, "Frankenstein", "and you?", register="book")
    assert lesson in turn["engines"]["lessons_in_prompt"]["injected"]
    assert lesson["detail"] in rec.calls[-1]["context"]


# -- /models, /health --------------------------------------------------------------


def test_models_shape_is_extended_and_additive(entity):
    _c, base, _ = entity
    st, m = call(base, "/models")
    assert st == 200
    assert set(m) == {"persona", "personas", "default", "registers", "register_voices", "persona_routes"}
    assert m["persona"] == "entity"
    assert m["personas"] == NAMES
    assert set(m["registers"]) == {"movie", "book"}
    assert m["registers"]["book"] == {"provider": "stub-frankenstein-book", "model": "stub-model-frankenstein-book"}
    assert m["register_voices"] == ["movie", "book"]
    assert m["persona_routes"] == {
        "Elara": {"provider": "stub-elara", "model": "stub-model-elara"},
        "ARCHETRON": {"provider": "stub-archetron", "model": "stub-model-archetron"},
    }


def test_models_reports_unconfigured_masks_without_keys(tmp_path, env):
    env.setenv("ELARA_PROVIDER", "subq")
    env.setenv("SUBQ_API_KEY", "stub-secret-value")
    c, server, base = serve(tmp_path, Recorder(), resolve=mask_seam.mask_route)
    try:
        _, m = call(base, "/models")
        assert "SUBQ_MODEL not set" in m["persona_routes"]["Elara"]["error"]
        assert "ARCHETRON_PROVIDER not set" in m["persona_routes"]["ARCHETRON"]["error"]
        assert "stub-secret-value" not in json.dumps(m)
    finally:
        server.shutdown()
        server.server_close()


def test_health_names_the_three_masks_only(entity):
    c, base, _ = entity
    chat(base, "Elara", "a secret thought")
    with c.lock:  # answers during a model call
        st, h = call(base, "/health")
    assert st == 200 and h == {"ok": True, "personas": SLUGS}


# -- boot -------------------------------------------------------------------------


def test_connector_main_ignores_cartridge_and_boots_the_entity(tmp_path, env, capsys):
    env.setenv("CARTRIDGE", str(tmp_path / "no-such-cartridge.json"))
    env.setenv("DATA_DIR", str(tmp_path))
    env.setenv("PORT", "not-a-port")  # stop main after boot, before serving
    env.setattr(conn, "load_dotenv", lambda _p: None)
    assert conn.main([]) == 2
    out = capsys.readouterr()
    assert "cartridge error" not in out.err
    model_map = json.loads(next(l for l in out.out.splitlines() if l.startswith("model map: "))[len("model map: "):])
    assert model_map["personas"] == NAMES
    assert "warning: Elara is not configured" in out.err  # a warning, not a boot failure
    assert (tmp_path / "entity" / "katie-state.json").is_file()
    assert not (tmp_path / "archetron").exists()


def test_main_warns_about_old_per_persona_records(tmp_path, env, capsys):
    (tmp_path / "archetron").mkdir()
    (tmp_path / "archetron" / "k-record.jsonl").write_text("", encoding="utf-8")
    env.setenv("DATA_DIR", str(tmp_path))
    env.setenv("PORT", "not-a-port")
    env.setattr(conn, "load_dotenv", lambda _p: None)
    assert conn.main([]) == 2
    err = capsys.readouterr().err
    assert "per-persona records" in err and "archetron" in err


def test_discord_bot_path_still_reads_cartridge(tmp_path, env):
    env.setenv("DISCORD_TOKEN", "t")
    env.setenv("META_MODEL_API_KEY", "k")
    env.setenv("CARTRIDGE", "cartridges/elara.json")
    cfg = load_config(env_path=tmp_path / ".env")
    assert cfg.cartridge_path.name == "elara.json"
