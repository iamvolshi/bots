"""The Curator's folders survive a restart: the record's durable copy.

A restart on Render is a wiped data dir. Here it is the same: the data dir
is deleted, a new connector boots on a fresh one, and the record comes back
from the store before the seed check runs. The model reply and the Curator's
judge are stubs (test doubles). The store is an in-memory double, and also
real Postgres when RECORD_STORE_TEST_URL is set.
"""
from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import curator
from bot.engines.curator_cases import pointers
from bot.persona import load_cartridge
from bot.record_store import PostgresStore, RecordMirror, RecordMismatch, restore, store_from_env

ROOT = Path(__file__).resolve().parent.parent
FILES = conn.SEED_FILES


class MemoryStoreStub:
    """A store double: chunks per file, in write order, like the real table."""

    def __init__(self):
        self.chunks: list[tuple[str, bytes]] = []
        self.writes = 0

    def load(self):
        out: dict[str, bytes] = {}
        for name, body in self.chunks:
            out[name] = out.get(name, b"") + body
        return out

    def write(self, appends, replaces):
        self.writes += 1
        for name, body in replaces.items():
            self.chunks = [c for c in self.chunks if c[0] != name] + [(name, body)]
        for name, body in appends.items():
            self.chunks.append((name, body))


def stores():
    yield pytest.param("memory", id="memory")
    yield pytest.param("postgres", id="postgres", marks=pytest.mark.skipif(
        not os.environ.get("RECORD_STORE_TEST_URL"), reason="RECORD_STORE_TEST_URL not set"))


def make_store(kind):
    if kind == "memory":
        return MemoryStoreStub()
    import psycopg
    url = os.environ["RECORD_STORE_TEST_URL"]
    with psycopg.connect(url) as c:
        c.execute("DROP TABLE IF EXISTS hackenstein_record_chunks")
        c.commit()
    return PostgresStore(url)


def boot(data: Path, store):
    """What main() does: restore, then the seed check, then the boot."""
    restored = restore(data, store, FILES)
    seeded = conn.seed_live_record(data)
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    c = conn.boot_connector(persona, data, lambda *a: "stub reply", resolve=lambda m, r: route,
                            record_store=store)
    return c, restored, seeded


def settle(c):
    assert c.curator.wait_idle(15)
    assert c.mirror.wait_idle(15)
    assert c.mirror.last_error is None, c.mirror.last_error


def folders(entries):
    return [e for e in entries if e["subject"].startswith("curator-folder-")]


@pytest.mark.parametrize("kind", list(stores()))
def test_a_filed_folder_survives_a_wiped_data_dir(tmp_path, kind):
    store = make_store(kind)
    first = tmp_path / "boot-1" / "entity"
    c, restored, seeded = boot(first, store)
    assert (restored, seeded) == (False, True)  # an empty store: the seed, as always
    c.chat({"message": "Tell me about Frankenstein's dog?", "persona": "Frankenstein", "register": "book"})
    settle(c)
    before = c.entries()
    [dog] = folders(before)
    assert dog["subject"] == "curator-folder-dog" and len(dog["case_file"]) == 1
    assert dog["case_file"][0] in {e["id"] for e in before}
    shutil.rmtree(first.parent)  # the restart: the ephemeral disk is gone

    second = tmp_path / "boot-2" / "entity"
    c2, restored, seeded = boot(second, store)
    assert (restored, seeded) == (True, False)  # the record came back; the seed did not copy
    after = c2.entries()
    assert after == before  # every entry, KID and id, byte for byte
    assert folders(after) == [dog]
    assert c2.loop.katie.verify_chain()[0]
    assert [e["kid"] for e in after[:29]] == list(range(1, 30))  # KIDs 1-29 untouched


@pytest.mark.parametrize("kind", list(stores()))
def test_appends_send_only_the_new_tail(tmp_path, kind):
    store = make_store(kind)
    c, _, _ = boot(tmp_path / "entity", store)
    settle(c)
    stored = store.load()
    seed_len = len(stored["k-record.jsonl"])
    c.chat({"message": "hello", "persona": "Frankenstein", "register": "book"})
    settle(c)
    now = store.load()["k-record.jsonl"]
    assert now[:seed_len] == stored["k-record.jsonl"] and len(now) > seed_len
    assert now == (tmp_path / "entity" / "k-record.jsonl").read_bytes()
    if kind == "memory":
        record_chunks = [b for n, b in store.chunks if n == "k-record.jsonl"]
        assert record_chunks[0] == stored["k-record.jsonl"] and len(record_chunks) == 2


def test_a_live_record_is_never_overwritten_by_the_store(tmp_path):
    store = MemoryStoreStub()
    store.chunks = [("k-record.jsonl", b"stored\n")]
    data = tmp_path / "entity"
    data.mkdir()
    (data / "k-record.jsonl").write_bytes(b"live\n")
    assert restore(data, store, FILES) is False
    assert (data / "k-record.jsonl").read_bytes() == b"live\n"


def test_a_disagreeing_live_record_never_overwrites_the_store(tmp_path):
    """A fresh seed (or another machine's record) must not clobber the durable copy."""
    store = MemoryStoreStub()
    store.chunks = [("k-record.jsonl", b'{"other": "record"}\n')]
    data = tmp_path / "entity"
    conn.seed_live_record(data)  # a local record that is not the stored one
    mirror = RecordMirror(data, store, threading.RLock(), FILES)
    with pytest.raises(RecordMismatch):
        mirror.sync_now()
    assert store.chunks == [("k-record.jsonl", b'{"other": "record"}\n')]


def test_a_mirror_failure_never_reaches_the_reply(tmp_path):
    class BrokenStoreStub(MemoryStoreStub):
        def write(self, appends, replaces):
            raise OSError("stub: the store is down")

    c, _, _ = boot(tmp_path / "entity", BrokenStoreStub())
    turn = c.chat({"message": "Tell me about the dog", "persona": "Frankenstein", "register": "book"})
    assert turn["engines"]["arche"]["reply"] == "stub reply"
    assert c.curator.wait_idle(15) and c.mirror.wait_idle(15)
    assert c.mirror.last_error == "OSError: stub: the store is down"
    assert folders(c.entries())  # the turn and the filing stand


def test_no_store_url_means_no_store():
    assert store_from_env({}) is None
    assert store_from_env({"RECORD_STORE_URL": "  "}) is None


def test_main_restores_before_the_seed_check(tmp_path, monkeypatch, capsys):
    store = MemoryStoreStub()
    first = tmp_path / "a" / "entity"
    c, _, _ = boot(first, store)
    c.chat({"message": "Tell me about Frankenstein's dog?", "persona": "Frankenstein", "register": "book"})
    settle(c)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "b"))
    monkeypatch.setenv("PORT", "not-a-port")  # stop main after boot, before serving
    monkeypatch.setenv("RECORD_STORE_URL", "postgresql://stub")
    monkeypatch.setattr(conn, "load_dotenv", lambda _p: None)
    monkeypatch.setattr(conn, "store_from_env", lambda: store)
    assert conn.main([]) == 2
    out = capsys.readouterr().out
    assert "k-record restored from the record store" in out and "k-record seeded from" not in out
    assert (tmp_path / "b" / "entity" / "k-record.jsonl").read_bytes() == (first / "k-record.jsonl").read_bytes()


def test_an_unreadable_store_is_not_used(tmp_path, monkeypatch, capsys):
    class DownStoreStub(MemoryStoreStub):
        def load(self):
            raise OSError("stub: unreachable")

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PORT", "not-a-port")
    monkeypatch.setattr(conn, "load_dotenv", lambda _p: None)
    monkeypatch.setattr(conn, "store_from_env", lambda: DownStoreStub())
    assert conn.main([]) == 2
    captured = capsys.readouterr()
    assert "record store unreadable, running on local files only" in captured.err
    assert "k-record seeded from" in captured.out


def test_pointers_read_the_case_file():
    content = "\n".join([
        "# dog", "- Status: EXPLICIT", "", "## Entries",
        "- 2026-11-25: curious, asked about Frankenstein's dog (turn KID 31, 01a2-ev-1)",
        "- 2026-11-25: opinion on dogs (turn KID 33, 01a2-ev-2)",
        "", "## Open items", "- 2026-11-25: question asked (turn KID 31)",
    ])
    assert pointers(content) == ["01a2-ev-1", "01a2-ev-2"]
    assert pointers("Curator folder: frankenstein-chapter-16\nentries: 1\nKIDs: 20") == []


def test_only_folder_entries_carry_case_file(tmp_path):
    c, _, _ = boot(tmp_path / "entity", MemoryStoreStub())
    c.chat({"message": "Tell me about the dog", "persona": "Frankenstein", "register": "book"})
    settle(c)
    for e in c.entries():
        assert ("case_file" in e) == e["subject"].startswith("curator-folder-"), e["subject"]
    assert curator.latest_folders(c.loop.katie)["dog"]


def test_the_store_never_prepares_statements():
    """Supabase's transaction pooler reuses backends across sessions, so
    psycopg's server-side prepared statements collide by name
    (DuplicatePreparedStatement) and every mirror write fails. The
    store's connection must prepare nothing."""
    import sys
    import types

    import bot.record_store as rs

    seen: dict = {}

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a, **k):
            return []

        def commit(self):
            pass

    def fake_connect(url, **kwargs):
        seen.update(kwargs)
        return FakeConn()

    real_psycopg = sys.modules.get("psycopg")
    sys.modules["psycopg"] = types.SimpleNamespace(connect=fake_connect)
    try:
        rs.PostgresStore("postgresql://example.invalid/db")
    finally:
        if real_psycopg is None:
            sys.modules.pop("psycopg", None)
        else:
            sys.modules["psycopg"] = real_psycopg
    assert seen.get("prepare_threshold", "missing") is None
    assert seen.get("connect_timeout") == 15
