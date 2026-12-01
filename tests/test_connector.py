"""Tests for the Audit UI connector (bot/connector.py).

Real loop on a tmp data dir, real HTTP on 127.0.0.1, a fake model
reply (no network, no key). Records are made by real /chat calls,
never written by hand; the tamper test edits one line of a record
the loop wrote, to prove the connector refuses to boot on it.
"""
import json
import logging
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import connector as conn
from bot.connector import (
    LEGACY_KID,
    boot_connector,
    is_live_at,
    make_handler,
    map_entry,
)
from bot.engines.katie import KatieError, KatieRecord
from bot.persona import load_cartridge

REPO = Path(__file__).resolve().parent.parent


from bot.config import ConfigError, Route

FAKE_ROUTE = Route(provider="stub", model="stub-model", api_key="k", url="")


def fake_resolve(mask, register):
    return FAKE_ROUTE


def fake_reply(route, user_text, history, system_prompt, engine_context):
    assert system_prompt  # the cartridge voice is always sent
    assert "ENGINE CONTEXT" in engine_context
    return f"heard: {user_text}"


@pytest.fixture
def served(tmp_path):
    persona = load_cartridge(REPO / "cartridges" / "archetron.json")
    c = boot_connector(persona, tmp_path / persona.slug, fake_reply, resolve=fake_resolve)
    server = conn.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield c, base
    server.shutdown()
    server.server_close()


def call(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        base + path, data=data,
        headers={"content-type": "application/json"},
        method="GET" if body is None else "POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


ENTRY_KEYS = {
    "id", "kid", "subject", "state", "authority", "pool", "k_start",
    "t_time", "e_time", "k_time", "evidence", "reason", "prev_hash", "register",
}


def records(c):
    """The loop's own parse of its record file."""
    if not c.loop.katie.record_path.is_file():
        return []
    return [
        KatieRecord.from_line(line)
        for line in c.loop.katie.record_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# -- the eight shapes ------------------------------------------------


def test_chat_shape_and_records_two_turns(served):
    c, base = served
    status, turn = call(base, "/chat", {"message": "hello there", "persona": "ARCHETRON"})
    assert status == 200
    assert turn["message"] == "hello there"
    assert turn["known"] is True
    assert turn["engines"]["arche"]["reply"] == "heard: hello there"
    assert turn["engines"]["lessons_in_prompt"]["injected"] == []
    assert turn["engines"]["lessons_in_prompt"]["held"] == []
    # ELLE's question work is reported on every turn, even when she had
    # nothing to open, close or reason over: an empty report, not an absence.
    assert turn["engines"]["elle_work"] == {"opened": [], "closed": [], "reasoned": 0, "changed": []}
    assert "links" not in turn
    katie = turn["engines"]["katie"]
    recs = records(c)
    assert [k["entry_id"] for k in katie] == [r.event_id for r in recs]
    # Each turn is a thing with its own KID number, in birth order.
    assert [k["kid"] for k in katie] == [1, 2]
    assert all(k["seated"] for k in katie)
    # Each unit carries its entry's evidence as filed, so the feed row
    # never waits on a record read to name it.
    assert [k["evidence"] for k in katie] == [", ".join(r.evidence) for r in recs]
    assert [r.role for r in recs] == ["user", "assistant"]


def test_chat_without_persona_is_400(served):
    c, base = served
    status, body = call(base, "/chat", {"message": "hi"})
    assert status == 400 and body["known_personas"] == ["ARCHETRON"]
    assert records(c) == []


def test_chat_unknown_persona_is_refused_naming_the_masks(served):
    c, base = served
    status, body = call(base, "/chat", {"message": "hi", "persona": "Nobody"})
    assert status == 400
    assert body["known_personas"] == ["ARCHETRON"]
    assert "Nobody" in body["error"] and "ARCHETRON" in body["error"]
    assert records(c) == []  # nothing recorded for a refused turn


def test_chat_register_for_a_mask_without_registers_is_400(served):
    c, base = served
    status, body = call(base, "/chat", {"message": "hi", "persona": "ARCHETRON", "register": "book"})
    assert status == 400 and "ARCHETRON has none" in body["error"]
    assert records(c) == []


def test_chat_bad_body(served):
    _, base = served
    assert call(base, "/chat", {"message": ""})[0] == 400
    assert call(base, "/chat", {"nope": 1})[0] == 400


def test_entries_match_the_loops_own_parse(served):
    c, base = served
    call(base, "/chat", {"message": "first", "persona": "ARCHETRON"})
    call(base, "/chat", {"message": "second", "persona": "ARCHETRON"})
    status, entries = call(base, "/entries")
    assert status == 200
    recs = records(c)
    assert len(entries) == len(recs) == 4
    for number, (entry, rec) in enumerate(zip(entries, recs), 1):
        assert set(entry) == ENTRY_KEYS
        assert entry == map_entry(rec, number)  # thing-KIDs 1-4, birth order


def test_belief_pool_rule(served):
    c, base = served
    call(base, "/chat", {"message": "first", "persona": "ARCHETRON"})
    recs = records(c)
    start_ms = recs[0].tek_t * 1000
    assert call(base, f"/belief-pool?at={start_ms - 1}")[1] == []
    status, live = call(base, f"/belief-pool?at={start_ms + 1000}")
    assert status == 200
    assert [e["id"] for e in live] == [r.event_id for r in recs]
    assert call(base, "/belief-pool")[0] == 400
    assert call(base, "/belief-pool?at=soon")[0] == 400


def test_is_live_at_bounds():
    rec = KatieRecord.from_line(json.dumps({
        "event_id": "e", "kid": "k", "subject": "turn", "state": "WILD",
        "authority": 5, "trust": 0.5, "k_start": 0, "k_end": None,
        "tek_t": 100, "tek_e": 0, "tek_k": 0, "evidence": [], "reason": "r",
        "prev_hash": "GENESIS", "entry_hash": "h", "day": 1, "tick": 1,
        "channel_id": 1,
    }))
    assert not is_live_at(rec, 99_999)
    assert is_live_at(rec, 100_000)  # start inclusive
    assert is_live_at(rec, 10**13)   # null k_end: still live


def test_chain_and_kidmap(served):
    c, base = served
    call(base, "/chat", {"message": "first", "persona": "ARCHETRON"})
    recs = records(c)
    status, kidmap = call(base, "/kidmap")
    assert status == 200
    # The full map, number -> tag: one KID per thing, the kernel's not in it.
    assert kidmap == {"1": recs[0].kid, "2": recs[1].kid}
    assert all(len(tag) == 32 for tag in kidmap.values())
    assert c.loop.katie.kid.tag not in kidmap.values()
    # /chain is per thing: KID 2 is the reply turn.
    status, chain = call(base, "/chain?kid=2&subject=turn")
    assert status == 200
    assert [e["id"] for e in chain] == [recs[1].event_id]
    assert chain[0]["kid"] == 2
    assert call(base, "/chain?kid=1&subject=nothing")[1] == []
    status, body = call(base, "/chain?kid=3&subject=turn")
    assert status == 404 and body["known_kids"] == 2
    assert call(base, "/chain?kid=0&subject=turn")[0] == 404
    assert call(base, "/chain?kid=x&subject=turn")[0] == 400
    assert call(base, "/chain?kid=1")[0] == 400


def test_chain_carries_a_things_regrades(served):
    c, base = served
    call(base, "/chat", {"message": "first", "persona": "ARCHETRON"})
    first = records(c)[0]
    with c.lock:
        regrade = c.loop.katie.regrade(
            stamp=c.loop.tempe.stamp(), event_id=first.event_id,
            authority=7, reason="checked",
        )
    status, chain = call(base, "/chain?kid=1&subject=turn")
    assert status == 200
    assert [e["id"] for e in chain] == [first.event_id, regrade.event_id]
    assert [e["kid"] for e in chain] == [1, 3]  # the regrade is a thing too


def test_kidmap_numbers_survive_restart(tmp_path):
    persona = load_cartridge(REPO / "cartridges" / "archetron.json")
    data = tmp_path / persona.slug
    c = boot_connector(persona, data, fake_reply, resolve=fake_resolve)
    c.chat({"message": "first", "persona": "ARCHETRON"})
    before = c.kidmap()
    entries = c.entries()
    again = boot_connector(persona, data, fake_reply, resolve=fake_resolve)
    # The numbers already minted are unchanged. "first" is a one-off
    # remark, not a subject, so the reboot's Curator filing adds nothing.
    assert len(before) == 2
    assert again.kidmap() == before
    assert again.entries() == entries


def test_record_by_booted_account(served):
    c, base = served
    call(base, "/chat", {"message": "first", "persona": "ARCHETRON"})
    status, rec = call(base, "/record/archetron")
    assert status == 200
    assert rec["account_id"] == "archetron"
    assert [e["id"] for e in rec["fields"]["turn"]] == [r.event_id for r in records(c)]
    status, body = call(base, "/record/someone")
    assert status == 404 and body["served_accounts"] == ["archetron"]


def test_lessons_mapping(served):
    _, base = served
    status, turn = call(base, "/chat", {"message": "I love thunderstorms at night", "persona": "ARCHETRON"})
    assert status == 200
    assert turn["engines"]["elle"] is None  # no candidate stage in the loop
    elle = turn["engines"]["elle_promoted"]
    assert elle is not None and elle["detail"].endswith("loves thunderstorms at night")
    status, lessons = call(base, "/lessons")
    assert status == 200 and len(lessons) == 1
    lesson = lessons[0]
    assert lesson == elle
    assert lesson["event_id"] == "elle-1"
    assert lesson["event_type"] == "derived:preference"
    assert lesson["rule"] is None  # the rule's name is in event_type
    assert lesson["subject"] is None
    assert lesson["status"] == "promoted"
    # The next turn carries it in its prompt: injected.
    status, turn2 = call(base, "/chat", {"message": "and now?", "persona": "ARCHETRON"})
    assert turn2["engines"]["lessons_in_prompt"]["injected"] == [lesson]


def test_ask_found_and_not_found(served):
    _, base = served
    call(base, "/chat", {"message": "the lighthouse keeper sings", "persona": "ARCHETRON"})
    status, found = call(base, "/ask", {"question": "who is the lighthouse keeper"})
    assert status == 200 and found["state"] == "found"
    assert found["provenance"] and "K-record day" in found["provenance"][0]["source"]
    status, none = call(base, "/ask", {"question": "zebra quantum"})
    assert none["state"] == "not_found" and none["provenance"] == [] and none["text"] == ""
    assert call(base, "/ask", {})[0] == 400


def test_update_is_not_served(served):
    _, base = served
    status, body = call(base, "/update", {"kid": 1})
    assert status == 404 and "not a connector call" in body["error"]


def raw(base, path, method="GET", data=None, headers=None):
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


def test_cors_loopback_origin_is_echoed(served):
    _, base = served
    origin = "http://127.0.0.1:5173"
    status, headers, _ = raw(base, "/chat", "OPTIONS", headers={"Origin": origin})
    assert status == 204 and headers["Access-Control-Allow-Origin"] == origin
    status, headers, _ = raw(base, "/kidmap", headers={"Origin": "http://localhost:4173"})
    assert status == 200 and headers["Access-Control-Allow-Origin"] == "http://localhost:4173"


def test_foreign_origin_is_refused(served, monkeypatch):
    c, base = served
    evil = "https://example.com"
    status, headers, _ = raw(base, "/chat", "OPTIONS", headers={"Origin": evil})
    assert status == 403 and "Access-Control-Allow-Origin" not in headers
    # A no-preflight POST from a foreign page is refused before the loop runs.
    status, _, body = raw(base, "/chat", "POST", b'{"message": "spend"}',
                          {"Origin": evil, "content-type": "text/plain"})
    assert status == 403 and "origin not allowed" in json.loads(body)["error"]
    assert records(c) == []
    assert raw(base, "/entries", headers={"Origin": "http://127.0.0.1.example.com"})[0] == 403
    monkeypatch.setenv("CONNECTOR_ALLOW_ORIGINS", "https://example.com/")
    assert raw(base, "/entries", headers={"Origin": evil})[0] == 200


def test_bad_bodies_are_400_in_words(served):
    _, base = served
    for data in (b"not json", b"[1, 2]"):
        status, _, body = raw(base, "/chat", "POST", data, {"content-type": "application/json"})
        assert status == 400 and json.loads(body)["error"]
    status, _, body = raw(base, "/chat", "POST", b"{}", {"Content-Length": "-5"})
    assert status == 400 and json.loads(body)["error"] == "bad Content-Length"


def test_unexpected_failure_is_a_500_in_words(served, monkeypatch):
    c, base = served
    monkeypatch.setattr(c, "entries", lambda: 1 / 0)
    status, _, body = raw(base, "/entries")
    assert status == 500 and "connector failed" in json.loads(body)["error"]


def test_model_failure_is_a_502_and_keeps_the_user_turn(tmp_path):
    persona = load_cartridge(REPO / "cartridges" / "archetron.json")

    def broken(*_a):
        raise RuntimeError("secret-ish provider detail")

    c = boot_connector(persona, tmp_path / "x", broken, resolve=fake_resolve)
    server = conn.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(c))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, body = call(f"http://127.0.0.1:{server.server_address[1]}", "/chat", {"message": "hi", "persona": "ARCHETRON"})
    finally:
        server.shutdown()
        server.server_close()
    assert status == 502
    assert "secret-ish" not in body["error"] and "recorded" in body["error"]
    # As in the bot on a ModelError: the user turn stays, no reply turn.
    assert [r.role for r in records(c)] == ["user"]


def test_rebound_host_and_huge_body_are_refused(served):
    c, base = served
    status, _, body = raw(base, "/entries", headers={"Host": "evil.example:8787"})
    assert status == 403 and "host not allowed" in json.loads(body)["error"]
    status, _, body = raw(base, "/chat", "POST", b"{}", {"Content-Length": str(conn.MAX_BODY_BYTES + 1)})
    assert status == 413
    assert records(c) == []
    assert not conn.origin_allowed("http://127.0.0.1:5173\n")


def test_connector_binds_loopback_by_default():
    assert conn.hosting.DEFAULT_HOST == "127.0.0.1"


# -- mappings --------------------------------------------------------


def test_entry_mapping_fields(served):
    c, base = served
    call(base, "/chat", {"message": "first", "persona": "ARCHETRON"})
    rec = records(c)[0]
    entry = map_entry(rec, c.loop.katie.kid_number(rec.kid))
    assert entry["id"] == rec.event_id
    assert entry["kid"] == 1
    assert map_entry(records(c)[1], 2)["kid"] == 2
    assert map_entry(rec, None)["kid"] == LEGACY_KID  # a legacy line
    assert entry["evidence"] == "Audit UI"  # [author_name], joined
    assert entry["k_time"] == "" and entry["e_time"] == ""
    assert entry["pool"] == "0"
    assert entry["state"] == "WILD" and entry["authority"] == 5
    assert entry["k_start"] == entry["t_time"]
    parsed = datetime.fromisoformat(entry["k_start"].replace("Z", "+00:00"))
    assert int(parsed.timestamp()) == rec.tek_t


def test_evidence_join_and_empty():
    base = {
        "event_id": "e", "kid": "k", "subject": "regrade", "state": "CANDIDATE",
        "authority": 7, "trust": 0.7, "k_start": 3, "k_end": None,
        "tek_t": 100, "tek_e": 0, "tek_k": 3, "reason": "r",
        "prev_hash": "p", "entry_hash": "h", "day": 1, "tick": 1, "channel_id": 1,
    }
    two = KatieRecord.from_line(json.dumps({**base, "evidence": ["a", "b"]}))
    none = KatieRecord.from_line(json.dumps({**base, "evidence": []}))
    assert map_entry(two, 1)["evidence"] == "a, b"
    assert map_entry(none, 1)["evidence"] == ""


# -- fail closed -----------------------------------------------------


def _tampered_dir(tmp_path):
    persona = load_cartridge(REPO / "cartridges" / "archetron.json")
    data_dir = tmp_path / conn.mask_seam.ENTITY_DIR  # the connector's shared dir
    c = boot_connector(persona, data_dir, fake_reply, resolve=fake_resolve)
    c.handle("POST", "/chat", {"message": "an honest line", "persona": "ARCHETRON"})
    path = c.loop.katie.record_path
    lines = path.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["content"] = "a rewritten line"
    lines[0] = json.dumps(row, sort_keys=True, ensure_ascii=False)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return persona, data_dir


def test_tampered_record_refuses_to_boot(tmp_path):
    persona, data_dir = _tampered_dir(tmp_path)
    with pytest.raises(KatieError):
        boot_connector(persona, data_dir, fake_reply, logging.getLogger("t"))


def test_main_exits_3_on_tampered_record(tmp_path, monkeypatch):
    _persona, data_dir = _tampered_dir(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(data_dir.parent))  # main boots DATA_DIR/entity
    # The repo .env must not leak into the environment of later tests.
    monkeypatch.setattr(conn, "load_dotenv", lambda _path: None)
    assert conn.main([]) == 3


# -- the echo guard and HEAD ------------------------------------------


def _boot_with_reply(tmp_path, reply_fn):
    persona = load_cartridge(REPO / "cartridges" / "archetron.json")
    return boot_connector(persona, tmp_path / persona.slug, reply_fn, resolve=fake_resolve)


def test_a_reply_that_echoes_the_user_is_retried_once(tmp_path):
    calls = []

    def echo_then_answer(route, user_text, history, system_prompt, engine_context):
        calls.append(engine_context)
        return user_text if len(calls) == 1 else "In my own words: noted."

    c = _boot_with_reply(tmp_path, echo_then_answer)
    out = c.chat({"message": "the creature is his victim", "persona": "ARCHETRON"})
    # The seam's "message" is the user's own words by contract; the
    # voice's reply rides engines.arche.reply.
    assert out["message"] == "the creature is his victim"
    assert out["engines"]["arche"]["reply"] == "In my own words: noted."
    assert len(calls) == 2
    assert "repeated the user's message" in calls[1]


def test_a_second_echo_stands_rather_than_erroring(tmp_path):
    calls = []

    def always_echo(route, user_text, history, system_prompt, engine_context):
        calls.append(1)
        return user_text

    c = _boot_with_reply(tmp_path, always_echo)
    out = c.chat({"message": "the creature is his victim", "persona": "ARCHETRON"})
    assert out["engines"]["arche"]["reply"] == "the creature is his victim"
    assert len(calls) == 2  # one retry, never a loop


def test_a_failed_echo_retry_keeps_the_first_reply(tmp_path):
    calls = []

    def echo_then_fail(route, user_text, history, system_prompt, engine_context):
        calls.append(1)
        if len(calls) == 1:
            return user_text
        raise RuntimeError("provider down")

    c = _boot_with_reply(tmp_path, echo_then_fail)
    out = c.chat({"message": "the creature is his victim", "persona": "ARCHETRON"})
    assert out["engines"]["arche"]["reply"] == "the creature is his victim"


def test_head_answers_like_get_without_a_body(served):
    _c, base = served
    req = urllib.request.Request(base + "/health", method="HEAD")
    with urllib.request.urlopen(req) as resp:
        assert resp.status == 200
        assert resp.read() == b""
        assert int(resp.headers["Content-Length"]) > 0
