"""One entity, one mask, three voices: Frankenstein's Book, Movie and
Young Frankenstein registers on ONE loop. Elara and ARCHETRON are cut.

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
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent
MASKS = mask_seam.load_masks(REPO / "cartridges")
SLUGS = ["frankenstein"]
NAMES = ["Frankenstein"]
REGISTERS = ["movie", "book", "young-frankenstein"]

ROUTE_ENV = (
    "MODEL_PROVIDER", "MODEL_NAME", "META_MODEL_API_KEY", "MODEL_API_KEY",
    "MOVIE_PROVIDER", "MOVIE_MODEL", "BOOK_PROVIDER", "BOOK_MODEL",
    "YOUNG_FRANKENSTEIN_PROVIDER", "YOUNG_FRANKENSTEIN_MODEL",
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
    """A test double: one stub route per register."""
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


# -- one mask, three voices, one loop --------------------------------------


def test_loads_the_one_mask_with_three_registers():
    assert [m.name for m in MASKS] == NAMES
    assert [m.slug for m in MASKS] == SLUGS
    assert [r for r, _ in MASKS[0].register_prompts] == REGISTERS


def test_the_three_voices_chat_on_one_loop_voice_and_route_follow_the_register(entity):
    c, base, rec = entity
    for register in REGISTERS:
        st, turn = chat(base, "Frankenstein", register=register)
        assert st == 200, turn
        tag = f"frankenstein-{register}"
        assert turn["served_by"] == {"provider": f"stub-{tag}", "model": f"stub-model-{tag}"}
    frank = MASKS[0]
    assert [call_["voice"] for call_ in rec.calls] == [frank.voice_for(r) for r in REGISTERS]
    assert len({call_["voice"] for call_ in rec.calls}) == 3  # three distinct voices
    assert c.loop.katie.kid is not None  # one kernel


def test_young_frankenstein_voice_is_final():
    voice = MASKS[0].voice_for("young-frankenstein")
    assert not voice.startswith("DRAFT")
    assert "Puttin' on the Ritz" in voice
    assert "Mel Brooks's Young Frankenstein (1974), played by Peter Boyle" in voice


def test_each_voice_carries_its_own_identity_and_the_shared_rule():
    """Each register prompt stands alone (voice_for never adds the base):
    it names who the creature is, from its own source, and ends with the
    same KID rule."""
    frank = MASKS[0]
    identity = {
        "book": "You are the creature from Mary Shelley's Frankenstein (1818).",
        "movie": "You are the creature from James Whale's Frankenstein (1931), played by Boris Karloff.",
        "young-frankenstein": "You are the creature from Mel Brooks's Young Frankenstein (1974), played by Peter Boyle.",
    }
    rule = "Never print a KID tag or an event id. Name a KID only by its number (KID 12); if it has none, do not name it."
    standing = "The history will hold turns from all three, not only your own."
    same_question = "Another voice may have answered this same question before you"
    for register, opening in identity.items():
        voice = frank.voice_for(register)
        assert voice.startswith(opening), register
        assert voice.endswith(rule), register
        assert standing in voice, register
        assert same_question in voice, register
        assert "Do not declare your name in your reply" in voice, register
        assert "1978" not in voice
    assert frank.voice_for("movie") != frank.system_prompt  # the fallback is not a register voice


def test_elara_and_archetron_are_400_naming_frankenstein(entity):
    c, base, _ = entity
    st, body = call(base, "/chat", {"message": "hi"})
    assert st == 400 and body["known_personas"] == NAMES
    for persona in ("Elara", "ARCHETRON", "Igor"):
        st, body = chat(base, persona, register="book")
        assert st == 400 and body["known_personas"] == NAMES
        assert "Frankenstein" in body["error"]
    assert c.loop.katie.entries() == []


def test_a_register_is_required_and_must_be_known(entity):
    c, base, _ = entity
    assert chat(base, "Frankenstein")[0] == 400
    st, body = chat(base, "Frankenstein", register="radio")
    assert st == 400 and "young-frankenstein" in body["error"]
    assert c.loop.katie.entries() == []


# -- routes (real config resolver) --------------------------------------------


def test_unconfigured_young_frankenstein_is_503_and_records_nothing(tmp_path, env):
    rec = Recorder()
    c, server, base = serve(tmp_path, rec, resolve=mask_seam.mask_route)
    try:
        env.setenv("META_MODEL_API_KEY", "stub-meta-key")
        st, body = chat(base, "Frankenstein", register="young-frankenstein")
        assert st == 503
        assert body["error"].startswith("Young Frankenstein is not configured")
        assert "YOUNG_FRANKENSTEIN_PROVIDER not set" in body["missing_config"]
        assert body["register"] == "young-frankenstein"
        # The provider alone is not enough: the model is never guessed.
        env.setenv("YOUNG_FRANKENSTEIN_PROVIDER", "meta")
        st, body = chat(base, "Frankenstein", register="young-frankenstein")
        assert st == 503 and "YOUNG_FRANKENSTEIN_MODEL not set" in body["missing_config"]
        # No fallback: Movie is configured and answers; Young Frankenstein still refuses.
        assert chat(base, "Frankenstein", register="movie")[0] == 200
        assert chat(base, "Frankenstein", register="young-frankenstein")[0] == 503
        assert len(c.loop.katie.entries()) == 2  # only the Movie turn
        assert len(rec.calls) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_young_frankenstein_routes_and_serves_its_own_model(tmp_path, env):
    env.setenv("YOUNG_FRANKENSTEIN_PROVIDER", "nvidia")
    env.setenv("YOUNG_FRANKENSTEIN_MODEL", "stub-yf-model-id")
    env.setenv("NVIDIA_API_KEY", "stub-nvidia-key")
    env.setenv("NVIDIA_MODEL", "stub-other-nvidia-id")  # the register's own model wins
    rec = Recorder()
    c, server, base = serve(tmp_path, rec, resolve=mask_seam.mask_route)
    try:
        st, turn = chat(base, "Frankenstein", register="young-frankenstein")
        assert st == 200
        assert turn["served_by"] == {"provider": "nvidia", "model": "stub-yf-model-id"}
        assert rec.calls[0]["route"] == {"provider": "nvidia", "model": "stub-yf-model-id"}
        assert rec.calls[0]["voice"] == MASKS[0].voice_for("young-frankenstein")
        _, m = call(base, "/models")
        assert m["registers"]["young-frankenstein"] == {"provider": "nvidia", "model": "stub-yf-model-id"}
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "provider, model, missing",
    [
        ("", "", "YOUNG_FRANKENSTEIN_PROVIDER not set"),
        ("meta", "", "YOUNG_FRANKENSTEIN_MODEL not set"),
        ("meta", "   ", "YOUNG_FRANKENSTEIN_MODEL not set"),
        ("carrier-pigeon", "stub-id", "YOUNG_FRANKENSTEIN_PROVIDER must be one of"),
    ],
)
def test_young_frankenstein_register_route_never_guesses(env, provider, model, missing):
    from bot.config import register_route
    env.setenv("META_MODEL_API_KEY", "stub-meta-key")
    env.setenv("YOUNG_FRANKENSTEIN_PROVIDER", provider)
    env.setenv("YOUNG_FRANKENSTEIN_MODEL", model)
    with pytest.raises(ConfigError, match=missing):
        register_route("young-frankenstein")


def test_mask_route_needs_a_register(env):
    with pytest.raises(ConfigError, match="needs a register"):
        mask_seam.mask_route(MASKS[0], None)
    elara = load_cartridge(REPO / "cartridges" / "elara.json")
    with pytest.raises(ConfigError, match="no registers"):
        mask_seam.mask_route(elara, None)


# -- one shared record ---------------------------------------------------------


def test_turns_from_all_three_voices_share_one_record(entity):
    c, base, _ = entity
    for register in REGISTERS:
        chat(base, "Frankenstein", f"from {register}", register=register)
    st, entries = call(base, "/entries")
    assert st == 200 and len(entries) == 6
    # One record, one KID per thing: six turns, numbers 1-6.
    assert [e["kid"] for e in entries] == [1, 2, 3, 4, 5, 6]
    _, chain = call(base, "/chain?kid=4&subject=turn")
    assert [e["id"] for e in chain] == [entries[3]["id"]]
    st, record = call(base, "/record/frankenstein")
    assert st == 200 and sum(len(v) for v in record["fields"].values()) == 6
    for slug in ("elara", "archetron", "igor"):
        st, body = call(base, f"/record/{slug}")
        assert st == 404 and body["served_accounts"] == SLUGS
        assert "frankenstein" in body["error"]


# -- THE PROOF: one ELLE ----------------------------------------------------------


def test_a_lesson_learned_on_one_voice_is_injected_on_another(entity):
    _c, base, rec = entity
    st, turn = chat(base, "Frankenstein", "I love thunderstorms at night", register="book")
    assert st == 200
    lesson = turn["engines"]["elle_promoted"]
    assert lesson is not None and lesson["detail"].endswith("loves thunderstorms at night")
    for register in ("young-frankenstein", "movie"):
        st, turn = chat(base, "Frankenstein", "what do you know about me?", register=register)
        assert st == 200
        assert lesson in turn["engines"]["lessons_in_prompt"]["injected"]
        # The other voice's model really saw it: ELLE carried it, not the models.
        assert lesson["detail"] in rec.calls[-1]["context"]


# -- /models, /health --------------------------------------------------------------


def test_models_shape_one_mask_three_registers(entity):
    _c, base, _ = entity
    st, m = call(base, "/models")
    assert st == 200
    assert set(m) == {"persona", "personas", "default", "registers", "register_voices"}
    assert "persona_routes" not in m
    assert m["persona"] == "entity"
    assert m["personas"] == NAMES
    assert list(m["registers"]) == REGISTERS
    assert m["registers"]["young-frankenstein"] == {
        "provider": "stub-frankenstein-young-frankenstein", "model": "stub-model-frankenstein-young-frankenstein",
    }
    assert m["register_voices"] == REGISTERS


def test_models_reports_unconfigured_registers_without_keys(tmp_path, env):
    env.setenv("BOOK_PROVIDER", "subq")
    env.setenv("SUBQ_API_KEY", "stub-secret-value")
    c, server, base = serve(tmp_path, Recorder(), resolve=mask_seam.mask_route)
    try:
        _, m = call(base, "/models")
        assert "SUBQ_MODEL not set" in m["registers"]["book"]["error"]
        assert "YOUNG_FRANKENSTEIN_PROVIDER not set" in m["registers"]["young-frankenstein"]["error"]
        assert "stub-secret-value" not in json.dumps(m)
    finally:
        server.shutdown()
        server.server_close()


def test_health_names_frankenstein_only(entity):
    c, base, _ = entity
    chat(base, "Frankenstein", "a secret thought", register="movie")
    with c.lock:  # answers during a model call
        st, h = call(base, "/health")
    assert st == 200 and h == {"ok": True, "personas": ["frankenstein"]}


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
    # A warning, not a boot failure.
    assert "warning: young-frankenstein is not configured" in out.err
    assert "Elara" not in out.err and "ARCHETRON" not in out.err
    assert (tmp_path / "entity" / "katie-state.json").is_file()


def test_main_warns_about_old_per_persona_records(tmp_path, env, capsys):
    for slug in ("frankenstein", "elara"):  # a cut mask's old record is flagged too
        (tmp_path / slug).mkdir()
        (tmp_path / slug / "k-record.jsonl").write_text("", encoding="utf-8")
    env.setenv("DATA_DIR", str(tmp_path))
    env.setenv("PORT", "not-a-port")
    env.setattr(conn, "load_dotenv", lambda _p: None)
    assert conn.main([]) == 2
    err = capsys.readouterr().err
    assert "per-persona records" in err and "frankenstein" in err and "elara" in err


def test_discord_bot_path_still_reads_cartridge(tmp_path, env):
    # The Elara / ARCHETRON cartridges stay for the Discord bots.
    env.setenv("DISCORD_TOKEN", "t")
    env.setenv("META_MODEL_API_KEY", "k")
    env.setenv("CARTRIDGE", "cartridges/elara.json")
    cfg = load_config(env_path=tmp_path / ".env")
    assert cfg.cartridge_path.name == "elara.json"
    assert (REPO / "cartridges" / "archetron.json").is_file()
