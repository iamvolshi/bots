"""TEMPE — the time layer, as a Python port of the N-10T Rust doctrine.

This is a PORT, not the Rust kernel. The real kernel is Rust in
~/workspace/n-10t/ (Phases 0-2 done):
- tempe-core/src/tick.rs — logical tick, monotonic, genesis 0
- tempe-clock/src/clock.rs — Timeline / LogicalClock, tick allocation
- calendar-overlay/src/lib.rs — day containers, OUTSIDE TEMPE
- tempe-seam (tempe-core/src/seam.rs + tempe-seam crate) — the feed
  port, tempe-seam-v1

There is no CLI binary and no FFI surface in that workspace, so a
Python bot cannot call the Rust kernel in this step. What this file
does is implement the same doctrine, in Python, and label it so:
- The day is the only constant. Days are counted absolutely from
  day 0 (1970-01-01 UTC) and the count never resets.
- A year is a container defined by its days: 365, or 366 for a leap
  container. No day is left outside a container.
- A week is a 7-day container. Weeks can split and spill across a
  year boundary — that is the same week, not two.
- The remainder day is day 365 of a 365-day year (day index 364).
  It is NOT a week-less non-day: it sits in the week straddling the
  year boundary.
- Ticks are monotonic within one process run (genesis 0), like the
  Rust LogicalClock.

What is NEW in this repo vs the live bots: the tick survives a
restart. TempeSocket takes an optional state_path (a small JSON
file next to the K-record); the tick is loaded at boot and saved
after every stamp, so a restart continues the count instead of
starting a new tick run at 0. The absolute day count is what
survives in any case — the tick now survives too.

When the real Rust kernel is wired in, this file is the socket it
plugs into: same stamp shape, same field names.
"""
from __future__ import annotations

import calendar
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

EPOCH = date(1970, 1, 1)


@dataclass(frozen=True)
class TempeStamp:
    """One TEMPE stamp for one incoming message."""

    wall_iso: str
    absolute_day: int  # days since day 0, never resets
    tick: int  # monotonic tick, genesis 0, persisted across restarts
    year: int
    day_index: int  # 0-based day inside the year container
    year_length: int  # 365 or 366
    is_remainder_day: bool  # day 365 of a 365-day year
    week_start_day: int  # absolute day the 7-day week started


def absolute_day(on: date) -> int:
    """Absolute day count for a date. Day 0 is 1970-01-01."""
    return (on - EPOCH).days


def year_container(on: date) -> tuple[int, int, int, bool]:
    """(year, day_index, year_length, is_remainder_day) for a date."""
    year = on.year
    year_length = 366 if calendar.isleap(year) else 365
    day_index = on.timetuple().tm_yday - 1
    is_remainder = year_length == 365 and day_index == 364
    return year, day_index, year_length, is_remainder


def week_start_day(abs_day: int) -> int:
    """Absolute day the 7-day container holding this day started.

    Weeks are counted from day 0 in 7-day containers, so a week can
    straddle a year boundary — that spill is the container.
    """
    return (abs_day // 7) * 7


class TempeSocket:
    """TEMPE time, fed to the consumer as an input.

    The consumer does not ask TEMPE 'what time is it' and build on
    the answer — TEMPE stamps each message as it arrives, in order.

    With state_path given, the tick is durable: loaded at boot,
    saved after every stamp. Without it (tests, dry runs), the
    tick is in-memory only, genesis 0 per process, as before.
    """

    def __init__(self, state_path: Path | None = None) -> None:
        self._state_path = state_path
        self._tick = 0
        if state_path is not None and state_path.is_file():
            try:
                saved = json.loads(state_path.read_text(encoding="utf-8"))
                self._tick = int(saved.get("tick", 0))
            except (ValueError, OSError, TypeError):
                # A corrupt state file must not brick the boot: the
                # absolute day is the constant, the tick restarts
                # at 0 and the restart is visible in the log.
                self._tick = 0

    def _save(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"tick": self._tick}, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self._state_path)

    def stamp(self, on: date | None = None) -> TempeStamp:
        """Stamp one message. Tick advances once per stamp, never back."""
        today = on or date.today()
        abs_day = absolute_day(today)
        year, day_index, year_length, is_remainder = year_container(today)
        stamp = TempeStamp(
            wall_iso=today.isoformat(),
            absolute_day=abs_day,
            tick=self._tick,
            year=year,
            day_index=day_index,
            year_length=year_length,
            is_remainder_day=is_remainder,
            week_start_day=week_start_day(abs_day),
        )
        self._tick += 1
        self._save()
        return stamp

    @property
    def tick(self) -> int:
        """Next tick to be issued."""
        return self._tick
