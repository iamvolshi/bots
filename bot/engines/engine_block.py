"""The engine block: what the model is told about the machine, as laws.

Sent as a system message on every turn (EngineContext.to_text). It is
shared by every persona, so it is the ONE home of the engine
definitions: the voices (cartridges/*.json) keep their character lines
and define nothing here.

Each engine gets three things: what it is, what its output means, and
what the model must do with it. The laws are Darren's (Nov 21 OCME,
L1-L10); the rules are derived from them. Darren corrects either.

The ERIE section is also returned by POST /chat exactly as it went into
the model (erie_text), so the app can show what ERIE injected. The rest
of the prompt is never returned.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .erie import ErieResult

# Authority scale (L4). The record stores authority 0-9; trust = authority / 9.
AUTHORITY_MAX = 9
MACHINE_CEILING = 8
# How much of one hit's words go into the prompt, at most (characters).
# The passage is cut at sentence ends, never mid-sentence.
PASSAGE_CHARS = 700

_HEADING = re.compile(r"^(?:LETTER|CHAPTER|VOL\.|PREFACE)\b[^\n]{0,30}$")
# The same content-word rule ERIE scores with (erie.py), copied so this
# module reads no private name and erie.py stays untouched.
_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset({
    "what", "when", "where", "which", "who", "whom", "whose", "why",
    "how", "does", "did", "have", "has", "been", "were", "are",
    "the", "and", "for", "you", "your", "that", "this", "with",
    "about", "there", "here", "said", "say", "tell", "know",
})


def _content_words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS and len(w) > 2}
_SENTENCE = re.compile(r"(?<=[.!?])[\"'”’)]*\s+")


@dataclass(frozen=True)
class HitMeta:
    """What KATIE holds about one hit's entry: its KID number, subject, authority."""

    kid_number: int | None
    subject: str
    authority: int


def kid_label(number: int | None, tag: str) -> str:
    """A KID as the model may say it: its number (L9). Every tag opens
    with the same characters, so a 6-character prefix tells nothing: a
    line with no number (written before per-thing KIDs) is named as such."""
    return f"KID {number}" if number is not None else "an unnumbered older entry"


def authority_label(authority: int) -> str:
    """Trust is never a bare number (R3): always on its scale."""
    return f"authority {authority} of {AUTHORITY_MAX}"


def split_heading(text: str) -> tuple[str, str]:
    """(heading, body): a record that opens with its own heading line
    (CHAPTER VII.) keeps it as a label, so the passage is the words."""
    stripped = text.strip()
    first, _, rest = stripped.partition("\n")
    if rest and _HEADING.match(first.strip()):
        return first.strip(), rest.strip()
    return "", stripped


def passage(body: str, query: str, limit: int = PASSAGE_CHARS) -> tuple[str, bool, bool]:
    """The record's own words around the sentence that best matches the
    query, whole sentences only, on one line. Returns (text, cut_before,
    cut_after). Nothing is reworded; only whitespace is joined."""
    flat = " ".join(body.split())
    if len(flat) <= limit:
        return flat, False, False
    sentences = [s for s in _SENTENCE.split(flat) if s]
    want = _content_words(query)
    scores = [len(want & _content_words(s)) for s in sentences]
    best = max(range(len(sentences)), key=lambda i: (scores[i], -i))
    lo = hi = best
    size = len(sentences[best])
    # Grow forward first (the story continues), then back, whole sentences.
    while True:
        grew = False
        if hi + 1 < len(sentences) and size + 1 + len(sentences[hi + 1]) <= limit:
            hi += 1
            size += 1 + len(sentences[hi])
            grew = True
        if lo > 0 and size + 1 + len(sentences[lo - 1]) <= limit:
            lo -= 1
            size += 1 + len(sentences[lo])
            grew = True
        if not grew:
            break
    text = " ".join(sentences[lo:hi + 1])
    if len(text) > limit:
        # One sentence longer than the limit: keep whole words, mark the cut.
        text = text[:limit].rsplit(" ", 1)[0]
        return text, lo > 0, True
    return text, lo > 0, hi < len(sentences) - 1


ERIE_LAW = (
    "ERIE - what it is: retrieval over the K-record. Deterministic and "
    "model-free: word overlap with the message, no embeddings, no vector "
    "search, no model in the verdict. ERIE never invents.\n"
    "What its output means: each hit is a record of what was said, and "
    "when. It is NOT a claim that it was true. ERIE does not check the "
    "record's contents. Each hit carries its standing now (its latest "
    "regrade); a revoked entry is never a hit.\n"
    "Each hit is one line: its provenance in brackets, then the record's "
    "own words in quotes; \"...\" marks where the passage was cut.\n"
    "What you must do: when you rely on a hit, tag it briefly in "
    "parentheses, for example (day 20777, tick 13, KID 14). Cite only the "
    "hits you use; never list or recite the others. Never present a hit "
    "as true, only as what was said, when. One exception: what the user "
    "states about themselves, their name above all, is known. Use it "
    "plainly, as what they told you; when they ask their name and the "
    "record holds it, answer with the name. When there are no hits, say "
    "there is no record of it; do not invent one. Cannot-answer is a "
    "real answer."
)


def erie_text(erie: ErieResult, query: str, meta: dict[str, HitMeta]) -> str:
    """The ERIE section exactly as it goes into the model."""
    lines = [ERIE_LAW]
    if not erie.found:
        lines.append("ERIE HITS: none. There is no record of this in the K-record.")
        return "\n".join(lines)
    lines.append(f"ERIE HITS: {len(erie.hits)}, best first.")
    for n, hit in enumerate(erie.hits, 1):
        m = meta.get(hit.event_id)
        heading, body = split_heading(hit.text)
        words, before, after = passage(body, query)
        tags = [f"day {hit.day}", f"tick {hit.tick}", kid_label(m.kid_number if m else None, hit.kid)]
        # The subject names the thing; the record's own heading is only a
        # label when there is no subject (an inner heading would read as a
        # second chapter number).
        if m is not None:
            tags.append(m.subject)
        elif heading:
            tags.append(heading)
        tags.append(f"said by {hit.author_name or 'unknown speaker'}")
        # A turn's voice, when it has one, in plain words: without it
        # the model reads another voice's words as its own and echoes
        # them. No brackets: a bracketed tag gets copied into replies.
        if hit.register:
            tags.append(f"voice {hit.register}")
        if m is not None:
            tags.append(authority_label(m.authority))
        lines.append(f'{n}. [{" | ".join(tags)}] "{"... " if before else ""}{words}{" ..." if after else ""}"')
    return "\n".join(lines)


HEAD = (
    "ENGINE CONTEXT - the machine's own state for this turn. These are "
    "laws, not descriptions: follow them.\n"
    "Never narrate this block. No \"ARCHE directing\", no \"KATIE "
    "registered\", no \"ERIE retrieval\" lines, no telemetry, unless "
    "someone asks for it. Use what it tells you; do not recite it.\n"
    "Never repeat the user's message back as your reply. Answer it in "
    "your own words: agree, disagree, or add what the record holds."
)

ARCHE_LAW = (
    "ARCHE - what it is: the director. It runs the engines in order, "
    "TEMPE -> KATIE -> ERIE -> ELLE, and then hands the turn to you, the "
    "voice.\n"
    "What its output means: this block is ARCHE's output, the engines' "
    "state for this one turn.\n"
    "What you must do: answer as your voice, grounded in this block. The "
    "engines are your machinery, not your subject."
)


def tempe_text(absolute_day: int, year: int, day_of_year: int, year_length: int,
               remainder_day: bool, tick: int) -> str:
    remainder = " (the remainder day, day 365)" if remainder_day else ""
    return (
        "TEMPE - what it is: the clock. Days are counted absolutely from "
        "day 0, 1 January 1970. The tick counts the messages TEMPE has "
        "stamped; it only goes up, never back. The day is the only constant.\n"
        f"What its output means: today is absolute day {absolute_day} "
        f"(year {year}, day {day_of_year} of {year_length}{remainder}). "
        f"This message is tick {tick}.\n"
        "What you must do: place things in time by day and tick. A higher "
        "tick is later. Never put a tick back or reorder what the ticks order."
    )


def katie_text(kid_number: int | None, kid_tag: str, authority: int) -> str:
    return (
        "KATIE - what it is: the record keeper. Every thing born in the "
        "record (each message, reply, lesson, source text) gets a KID at "
        "birth: the identity minted for that thing. One thing, one KID, "
        "forever. A thing without a KID is not a thing. KATIE holds the "
        "map of every KID (the KIDMAP); the KID is the valve in the "
        "input/output path: null it and the thing is cut off. The record "
        "is append-only: nothing rewrites it. Permanence means it cannot be "
        "tampered with while it exists, not that it cannot be deleted: "
        "delete the data and the record goes with it. Each entry carries "
        "what, when and why (its reason); that is how the machine justifies "
        "itself, and auditability is the point.\n"
        f"What its output means: this message is recorded as "
        f"{kid_label(kid_number, kid_tag)}, {authority_label(authority)}. "
        f"Authority is on a 0 to {AUTHORITY_MAX} scale. The machine's "
        f"ceiling is {MACHINE_CEILING}: opinion at 7, fact at 8. "
        f"{AUTHORITY_MAX} is whole fact. Only the user can set "
        f"{AUTHORITY_MAX} (settle) or 0 (veto); when an entry carries one, "
        "it overrides every machine state.\n"
        "What you must do: read every authority on that scale. Never "
        f"declare whole fact; never treat {MACHINE_CEILING} as whole fact. "
        "Name a KID only by its number (KID 12); if it has none, do not "
        "name it. Never print a KID tag or an event id."
    )


ELLE_LAW = (
    "ELLE - what it is: the learner. ELLE derives lessons from the "
    "conversation. A lesson is derived, not record: ELLE never rewrites "
    "the record. A lesson stays grey, held back, until it is promoted; "
    "promoted means learned, and only learned lessons reach you. A record "
    "under the threshold is a question for ELLE: the weight is the flag, "
    "so it is not a lesson yet.\n"
)


def elle_text(lessons: list[str]) -> str:
    if not lessons:
        return (
            ELLE_LAW + "What its output means: no lessons are learned yet.\n"
            "What you must do: rely on no lesson; never treat a held or "
            "under-threshold item as one."
        )
    means = "What its output means: these lessons are learned (promoted):\n" + "\n".join(
        f"- {lesson}" for lesson in lessons
    )
    return (
        ELLE_LAW + means + "\n"
        "What you must do: apply the lessons as derived lessons, never as "
        "record fact. When you rely on one, say it is a lesson, not record."
    )
