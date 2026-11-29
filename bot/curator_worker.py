"""The Curator on his own time: filing never sits in a reply's path.

Darren, Nov 23: nothing waits for the Curator. A /chat turn asks for a
filing (`request`) and returns at once; one background thread does the
filing. It runs in three phases so the slow part never holds the record:

1. snapshot, under the connector lock: the user's turns (fast);
2. find the cases, judge included, with NO lock held: the Curator's own
   model calls on his own key and connection (the NIM_MODEL chat model), which may
   take minutes, while chat goes on;
3. file the folders, under the connector lock (fast).

Requests that pile up while a filing runs fold into the next one: each
filing reads every turn, so one run covers them all. A failed filing is
logged and dropped; the turn stands, and a failed judge leaves its
candidates waiting (no folder), the reason in `waiting`.
"""
from __future__ import annotations

import logging
import threading

from .engines import curator
from .engines.curator_cases import snapshot, weigh


class CuratorWorker:
    def __init__(self, loop, lock: threading.Lock, judge=None, logger: logging.Logger | None = None) -> None:
        self.loop, self.lock, self.judge = loop, lock, judge
        self.log = logger or logging.getLogger("curator")
        self._filing = threading.Lock()  # one filing at a time: worker or /curator/file
        self._wake = threading.Condition()
        self._pending = False
        self._busy = False
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.runs = 0
        self.waiting: dict[str, str] = {}  # inferred word -> why it has no folder yet
        # Called after every filing that landed (the record mirror's cue).
        self.on_filed = None

    # -- the filing, in three phases ------------------------------------------

    def file_now(self) -> list[curator.Filed]:
        """One filing, start to end. Takes the connector lock only for
        the fast phases; the judge runs unlocked."""
        with self._filing:
            with self.lock:
                snap = snapshot(self.loop.katie)
            cases, self.waiting = weigh(snap, self.judge)  # the judge's calls: no lock held
            with self.lock:
                return curator.file_cases(self.loop.katie, self.loop.tempe, cases)

    # -- the background thread --------------------------------------------------

    def request(self) -> None:
        """Ask for a filing after this turn. Returns at once."""
        with self._wake:
            self._pending = True
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="curator", daemon=True)
                self._thread.start()
            self._wake.notify_all()

    def _run(self) -> None:
        while True:
            with self._wake:
                while not self._pending:
                    self._wake.wait()
                self._pending = False
                self._busy = True
            try:
                report = self.file_now()
                self.last_error = None
                if self.on_filed is not None:
                    self.on_filed()
                self.log.info("curator filed: %s", ", ".join(f"{f.subject}={f.action}" for f in report) or "nothing")
            except Exception as exc:  # never reaches a reply: logged, the turn stands
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.log.warning("curator filing failed: %s", self.last_error)
            finally:
                with self._wake:
                    self._busy = False
                    self.runs += 1
                    self._wake.notify_all()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """True once no filing is asked for or running (tests, shutdown)."""
        with self._wake:
            return self._wake.wait_for(lambda: not self._pending and not self._busy, timeout)
