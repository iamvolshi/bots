"""ELLE on her own time: she works the record when it moves, no chat turn needed.

OCME-016-hack. A /chat turn is no longer the only thing that wakes ELLE. One
background thread watches the K-record. ELLE keeps a marker (how many record
entries she has processed) in elle-state.json, next to her lessons log. When
the record grows past it and has stayed quiet for the debounce window, one
pass runs:

1. derive() over the unprocessed turns (preference and correction candidates
   only), then work_questions() over her open questions;
2. the results go to the record and the lessons log exactly as on a turn;
3. the marker moves to the record's size and is saved.

She calls her model route only when there is something to ask: derive()
judges new candidates only, and the reasoner runs only over a non-empty pile.
No candidates and no open questions: no model call. A record that did not
move: no pass at all.

Background work never posts to chat. What a pass opened, closed or changed
waits in `pending`; the next turn's elle_work takes it (`take`), so the turn
reports it. The elle_work shape does not change.

shortcut: the pass holds the connector lock end to end (a judge call can make
a chat turn wait up to about 20s). Move the model calls outside the lock, as
the Curator does, if that wait is ever felt.
shortcut: a candidate whose judge call failed is not retried in the
background (the marker moves past it); the next chat turn re-derives it.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

STATE_FILE = "elle-state.json"


class ElleWorker:
    def __init__(self, loop, lock, debounce_s: float = 5.0, poll_s: float | None = None,
                 logger: logging.Logger | None = None) -> None:
        self.loop, self.lock = loop, lock
        self.debounce_s = debounce_s
        self.poll_s = poll_s if poll_s is not None else max(0.05, min(1.0, debounce_s / 4))
        self.log = logger or logging.getLogger("elle")
        self.path: Path = loop.data_dir / STATE_FILE
        self.on_pass = None  # called after a pass landed (the record mirror's cue)
        self.passes = 0
        self.last_error: str | None = None
        self.pending = self._empty()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._seen = -1  # the record size the debounce last saw
        self._changed_at = 0.0
        self.marker = self._load()

    # -- the marker ---------------------------------------------------------

    @staticmethod
    def _empty() -> dict:
        return {"opened": [], "closed": [], "reasoned": 0, "changed": []}

    def _size(self) -> int:
        return len(self.loop.katie.entries())

    def _load(self) -> int:
        """Where she stopped. No state file (a fresh boot): the record as it
        stands is already behind her, so the seed is never scanned."""
        size = self._size()
        try:
            marker = int(json.loads(self.path.read_text(encoding="utf-8"))["processed_entries"])
        except (OSError, ValueError, KeyError, TypeError):
            marker = size
            self._save(marker)
        return min(max(marker, 0), size)

    def _save(self, marker: int) -> None:
        tmp = self.path.with_name(f".{STATE_FILE}.tmp")
        tmp.write_text(json.dumps({"processed_entries": marker}, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    def mark(self) -> None:
        """A chat turn ran ELLE inline: the record as it stands is processed.
        Call with the connector lock held."""
        self.marker = self._size()
        self._save(self.marker)

    def take(self) -> dict:
        """Background work since the last turn; the turn reports it. Lock held."""
        out, self.pending = self.pending, self._empty()
        return out

    # -- one pass -------------------------------------------------------------

    def run_pass(self) -> bool:
        """One pass if the record moved past the marker. True if it ran."""
        with self.lock:
            entries = self.loop.katie.entries()
            if len(entries) <= self.marker:
                return False
            new_ids = {e.event_id for e in entries[self.marker:]}
            revoked = self.loop.katie.revoked()
            turns = [
                {"role": t.role, "content": t.content, "author_name": t.author_name,
                 "author_id": t.author_id, "day": t.day, "tick": t.tick, "event_id": t.event_id}
                for t in self.loop.katie.turns()
                if t.event_id in new_ids and t.event_id not in revoked
            ]
            if turns:
                stamp = self.loop.tempe.stamp()
                self.loop.elle.derive(history=turns, day=stamp.absolute_day, tick=stamp.tick)
            work = self.loop.work_questions()
            self.pending["opened"] += work["opened"]
            self.pending["closed"] += work["closed"]
            self.pending["reasoned"] += work["reasoned"]
            self.pending["changed"] += work["changed"]
            self.mark()  # her own folders are behind her too
            self.passes += 1
        return True

    # -- the thread -------------------------------------------------------------

    def tick(self, now: float | None = None) -> bool:
        """One look at the record; a pass once it has been still for the
        debounce window. True if a pass ran."""
        now = time.monotonic() if now is None else now
        size = self._size()
        if size <= self.marker:
            self._seen = -1
            return False
        if size != self._seen:  # still moving: a burst is one pass
            self._seen, self._changed_at = size, now
            return False
        if now - self._changed_at < self.debounce_s:
            return False
        self._seen = -1
        try:
            ran = self.run_pass()
            self.last_error = None
        except Exception as exc:  # never reaches a reply: logged, the record stands
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.log.warning("ELLE background pass failed: %s", self.last_error)
            return False
        if ran and self.on_pass is not None:
            self.on_pass()
        return ran

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="elle-background", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.poll_s):
            try:
                self.tick()
            except Exception as exc:  # the thread outlives any one look
                self.log.warning("ELLE background look failed: %s", exc)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(5)
