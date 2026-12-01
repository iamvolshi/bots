"""The record outlives a restart: a durable copy of the record files.

Render's filesystem is ephemeral: a restart wipes the data dir, the next boot
finds no live record and copies the seed in again, and every Curator folder
is gone (Darren, Nov 25). This module keeps a byte-exact copy of the record
files in Postgres and puts it back before the seed check runs.

The record format does not change. The files are copied as they are
(k-record.jsonl, katie-state.json, tempe-state.json, the kidmap), so a
restored record verifies its own hash chain like any other. The seed rule
does not change either: the seed still copies in only when no live record
exists, and a restored record IS the live record.

- RECORD_STORE_URL (a Postgres URL, env only) turns it on. Unset: the
  connector runs as before, on local files only.
- A copy is written after a turn, a filing and a boot (RecordMirror, its own
  thread): the files are read under the connector lock, uploaded outside it,
  all files in one transaction. An append-only file sends only its new
  tail; a file whose head changed is sent whole.
- A mirror failure is logged and never reaches a reply; the next sync tries
  again from where the store stands.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

log = logging.getLogger("record-store")

TABLE = "hackenstein_record_chunks"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    seq        BIGSERIAL PRIMARY KEY,
    name       TEXT NOT NULL,
    body       BYTEA NOT NULL,
    written_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS {TABLE}_name ON {TABLE} (name, seq);
"""
RECORD_FILE = "k-record.jsonl"


class RecordMismatch(Exception):
    """The live record is not the stored record plus new lines: never overwritten."""


class Store(Protocol):
    def load(self) -> dict[str, bytes]: ...

    def write(self, appends: dict[str, bytes], replaces: dict[str, bytes]) -> None: ...


class PostgresStore:
    """Chunks per file, in write order; a file is the join of its chunks."""

    def __init__(self, url: str, connect: Callable | None = None) -> None:
        if connect is None:
            import psycopg
            # No server-side prepared statements: Supabase's transaction
            # pooler reuses backends across sessions, so a prepared
            # statement name collides (DuplicatePreparedStatement) and
            # every mirror write fails. Plain queries pool cleanly.
            connect = lambda: psycopg.connect(  # noqa: E731
                url, connect_timeout=15, prepare_threshold=None)
        self._connect = connect
        with self._connect() as conn:
            conn.execute(SCHEMA)
            conn.commit()

    def load(self) -> dict[str, bytes]:
        out: dict[str, bytearray] = {}
        with self._connect() as conn:
            for name, body in conn.execute(f"SELECT name, body FROM {TABLE} ORDER BY seq"):
                out.setdefault(name, bytearray()).extend(bytes(body))
        return {k: bytes(v) for k, v in out.items()}

    def write(self, appends: dict[str, bytes], replaces: dict[str, bytes]) -> None:
        """One transaction: every file's change lands, or none does."""
        with self._connect() as conn:
            for name, body in replaces.items():
                conn.execute(f"DELETE FROM {TABLE} WHERE name = %s", (name,))
                conn.execute(f"INSERT INTO {TABLE} (name, body) VALUES (%s, %s)", (name, body))
            for name, body in appends.items():
                conn.execute(f"INSERT INTO {TABLE} (name, body) VALUES (%s, %s)", (name, body))
            conn.commit()


def store_from_env(environ: dict | None = None) -> PostgresStore | None:
    env = os.environ if environ is None else environ
    url = env.get("RECORD_STORE_URL", "").strip()
    return PostgresStore(url) if url else None


def restore(data_dir: Path, store: Store, names: tuple[str, ...]) -> bool:
    """Put the stored record back when there is no live record. True if restored.

    A live record is never overwritten; a store without a record restores
    nothing (the seed check then runs as always)."""
    if (data_dir / RECORD_FILE).exists():
        return False
    files = store.load()
    if not files.get(RECORD_FILE):
        return False
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        if name in files:
            tmp = data_dir / f".{name}.restore"
            tmp.write_bytes(files[name])
            tmp.replace(data_dir / name)
    return True


@dataclass
class _Seen:
    length: int
    head_sha: str


class RecordMirror:
    """Copies the record files to the store after a write, on its own thread."""

    def __init__(self, data_dir: Path, store: Store, lock: threading.RLock, names: tuple[str, ...],
                 logger: logging.Logger | None = None) -> None:
        self.data_dir, self.store, self.lock, self.names = data_dir, store, lock, names
        self.log = logger or log
        self._seen: dict[str, _Seen] = {}
        self._known = False  # _seen read from the store yet
        self._wake = threading.Condition()
        self._pending = self._busy = False
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.syncs = 0

    def _read(self) -> dict[str, bytes]:
        with self.lock:  # a consistent set: no write lands between the files
            return {n: (self.data_dir / n).read_bytes() for n in self.names if (self.data_dir / n).exists()}

    def sync_now(self) -> None:
        if not self._known:
            stored = self.store.load()
            self._seen = {n: _Seen(len(b), hashlib.sha256(b).hexdigest()) for n, b in stored.items()}
            self._known = True
        files = self._read()
        # The guard: the stored record must be the head of the live one. A
        # live record that disagrees (a fresh seed, another machine's record)
        # never overwrites the durable copy; the sync stops and says so.
        rec, seen_rec = files.get(RECORD_FILE, b""), self._seen.get(RECORD_FILE)
        if seen_rec and seen_rec.length and not (
                len(rec) >= seen_rec.length
                and hashlib.sha256(rec[:seen_rec.length]).hexdigest() == seen_rec.head_sha):
            raise RecordMismatch("the live k-record is not the stored one plus new lines; not mirrored")
        appends, replaces = {}, {}
        for name, body in files.items():
            seen = self._seen.get(name)
            if seen and len(body) >= seen.length and hashlib.sha256(body[:seen.length]).hexdigest() == seen.head_sha:
                if len(body) > seen.length:
                    appends[name] = body[seen.length:]
            else:
                replaces[name] = body
        if appends or replaces:
            self.store.write(appends, replaces)
        self._seen = {n: _Seen(len(b), hashlib.sha256(b).hexdigest()) for n, b in files.items()}
        self.syncs += 1

    def request(self) -> None:
        with self._wake:
            self._pending = True
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="record-mirror", daemon=True)
                self._thread.start()
            self._wake.notify_all()

    def _run(self) -> None:
        while True:
            with self._wake:
                while not self._pending:
                    self._wake.wait()
                self._pending, self._busy = False, True
            try:
                self.sync_now()
                self.last_error = None
            except Exception as exc:  # never reaches a reply
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._known = False  # re-read the store's state next time
                self.log.warning("record mirror failed: %s", self.last_error)
            finally:
                with self._wake:
                    self._busy = False
                    self._wake.notify_all()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        with self._wake:
            return self._wake.wait_for(lambda: not self._pending and not self._busy, timeout)
