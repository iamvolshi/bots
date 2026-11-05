"""Per-user rate limiting for the ARCHETRON bot. No state leaves the process.

Rule (v1, polish phase): at most 1 reply per user per 5 seconds.
A user who talks faster than that is ignored, silently — no lecture,
no warning message. The limiter is in-memory only; a restart resets it.
"""
from __future__ import annotations

import time

WINDOW_SECONDS = 5.0


class RateLimiter:
    def __init__(self, window: float = WINDOW_SECONDS) -> None:
        self._window = window
        self._last: dict[int, float] = {}

    def allow(self, user_id: int, now: float | None = None) -> bool:
        """True if this user may be answered now; records the hit."""
        moment = time.monotonic() if now is None else now
        last = self._last.get(user_id)
        if last is not None and moment - last < self._window:
            return False
        self._last[user_id] = moment
        return True
