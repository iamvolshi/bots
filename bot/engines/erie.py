"""ERIE — retrieval, deterministic and model-free, over the DURABLE pool.

What is real here: retrieval over the K-record itself — every turn
the bot has ever recorded, with its provenance (absolute day, tick,
KID, event id) — not the last 8 turns in RAM. Keyword overlap,
scored deterministically. No model call, no guessing.

What is NOT the real ERIE engine: the real engine is volshi-ai/ERIE
(~70k LOC, execute_question over a host RetrievalAdapter, with a
planner, binder, sufficiency gate, docket and trace). Vendoring it
into a Discord bot would drag its whole package and its MCP
surface in for one adapter call. This file is a faithful MINIMAL
port of the contract that matters here: a question in, a supported
answer or an explicit cannot-answer out, with provenance on every
hit. The retrieval rule is the same shape as the live bot's socket
(keyword overlap, deterministic) — the pool is what changed: the
durable K-record instead of 8 turns of RAM.

ERIE does not verify the pool's contents. A hit is a record of
what was said, when — not a claim that it was true.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_WORD = re.compile(r"[a-z0-9]+")

# Words too common to retrieve on.
_STOPWORDS = frozenset({
    "what", "when", "where", "which", "who", "whom", "whose", "why",
    "how", "does", "did", "have", "has", "been", "were", "are",
    "the", "and", "for", "you", "your", "that", "this", "with",
    "about", "there", "here", "said", "say", "tell", "know",
})


@dataclass(frozen=True)
class ErieHit:
    """One retrieved turn, with its provenance."""

    day: int
    tick: int
    text: str
    kid: str = ""
    event_id: str = ""
    author_name: str = ""
    # Which persona voice spoke ("movie", "book", "young-frankenstein", "").
    register: str = ""


@dataclass
class ErieResult:
    """A retrieval result: hits, or an honest cannot-answer."""

    found: bool
    hits: list[ErieHit] = field(default_factory=list)

    @classmethod
    def cannot_answer(cls) -> ErieResult:
        return cls(found=False, hits=[])


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS}


def _content_words(text: str) -> set[str]:
    """Content words of a turn: length > 2, stopwords removed."""
    return {w for w in _words(text) if len(w) > 2}


class ErieRetriever:
    """ERIE retrieval port, over the durable K-record pool."""

    def retrieve(
        self, *, pool: list[dict], query: str, limit: int = 3,
    ) -> ErieResult:
        """Deterministic keyword retrieval. No model, no invention.

        `pool` is turns as dicts with content/day/tick (KATIE
        records expose exactly this shape — see katie.KatieRecord).
        Turns are scored by content-word overlap with the query;
        ties break toward the most recent tick, so the newest
        saying of a thing wins over an old one.
        """
        want = _content_words(query)
        if not want:
            return ErieResult.cannot_answer()
        scored: list[tuple[int, int, ErieHit]] = []
        for turn in pool:
            text = str(turn.get("content", ""))
            overlap = len(want & _content_words(text))
            if not overlap:
                continue
            scored.append(
                (
                    overlap,
                    int(turn.get("tick", -1)),
                    ErieHit(
                        day=int(turn.get("day", -1)),
                        tick=int(turn.get("tick", -1)),
                        text=text,
                        kid=str(turn.get("kid", "")),
                        event_id=str(turn.get("event_id", "")),
                        author_name=str(turn.get("author_name", "")),
                        register=str(turn.get("register", "")),
                    ),
                )
            )
        if not scored:
            return ErieResult.cannot_answer()
        scored.sort(key=lambda item: (-item[0], -item[1]))
        return ErieResult(
            found=True, hits=[hit for _, _, hit in scored[:limit]]
        )


# Backwards-compatible name: the live bot called it ErieSocket.
ErieSocket = ErieRetriever
