"""ELLE — the learning loop. Derived lessons, actually derived.

Rules (Darren's ELLE doctrine):
- ELLE listens and reads only. She never rewrites a chapter, a pool,
  or the K-record. A lesson is derived, labelled derived, and
  appended separately. Old versions stay visible.
- A lesson is a framework about the user — a higher reasoning
  framework the machine applies to itself — not a preference file
  and not a personnel file.

What is real here: derive() is implemented. Deterministic rules
over the durable turn pool — no model call, no invention:
- Preference: "I like / love / prefer / hate ..." in a user turn
  becomes a lesson naming the preference and who holds it.
- Repetition: a content word coming up in 3+ distinct user turns
  becomes a lesson that the topic recurs.
- Correction: a user turn that corrects the bot ("no, ...",
  "I meant ...", "actually ...") becomes a lesson quoting the
  correction, so the machine does not repeat the mistake.
A lesson is derived once: derive() dedupes against every lesson
already in the log, so a restart does not re-derive the same
lesson and the log never fills with copies.

What is NOT the real ELLE engine: the real engine is volshi-ai/ELLE
(SlowPathCoordinator, gossip, maturity signals, JSONL store with
replay). This file is a faithful MINIMAL port of the contract that
matters here: lessons derived from history, labelled derived,
appended separately, never applied to the record. The real ELLE's
judgment step — a CognitiveProvider whose reply is mapped by a
keyword ladder (REJECTED -> discard, CONCLUDED -> form Rule) — is
a SOCKET here, not wired: the provider socket is the bot's model
call (bot/model.py generate_reply). v1 derive() runs the
deterministic rules only and never calls the model; no Rule ever
forms from a model judgment in v1, and none is claimed.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..known_persons import BOT_NAMES, KNOWN_MEMBERS, KNOWN_PERSONS

# Words too common to count as a recurring topic.
_STOPWORDS = frozenset({
    "that", "this", "with", "about", "there", "here", "when", "what",
    "have", "been", "were", "your", "you", "just", "like", "really",
    "going", "think", "know", "want", "said", "says", "tell", "much",
    "more", "some", "then", "than", "them", "they", "from", "into",
    "over", "under", "after", "before", "again", "still", "also",
})

_PREFERENCE = re.compile(
    r"\bi\s+(like|love|prefer|hate|enjoy|adore|dislike)\b\s+(.{1,80})",
    re.IGNORECASE,
)
_CORRECTION = re.compile(
    r"^\s*(no[,! ]|actually[, ]|i meant\b|not that\b|wrong\b)",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-z0-9]+")


# Words that are never a recurring topic: a Discord id tokenized
# as a word, and a known person's name or handle — names recur in
# nearly every attributed turn, so they would always "come up
# often" without ever being a topic.
_NOISE_WORDS = frozenset(
    {str(person_id) for person_id in KNOWN_PERSONS}
    | {name.lower() for name, _who in KNOWN_PERSONS.values()}
    | set(KNOWN_MEMBERS)
)


def _is_bot_turn(turn: dict) -> bool:
    """True when this turn was authored by one of the bots.

    The author id is the reliable signal (the pool carries it
    since 2026-11-05); the author name is the fallback for turns
    recorded before that, or without an id.
    """
    author_id = turn.get("author_id")
    if author_id is not None and author_id in KNOWN_PERSONS:
        return KNOWN_PERSONS[author_id][0].lower() in BOT_NAMES
    name = str(turn.get("author_name", "") or "").strip().lower()
    return name in BOT_NAMES


def _is_noise_word(word: str) -> bool:
    """True for a token that can never be a topic: all digits
    (a Discord id, or any number), or a known person's name/id."""
    if word.isdigit():
        return True
    return word in _NOISE_WORDS


@dataclass(frozen=True)
class ElleLesson:
    """One derived lesson. Labelled derived, never record."""

    text: str
    day: int
    tick: int
    source: str = "explicit"


class ElleEngine:
    """ELLE learning-loop port. Append-only, derived only."""

    def __init__(self, log_path: Path | None = None) -> None:
        self._log_path = log_path
        self._lessons: list[str] = []
        self._known: set[str] = set()
        if log_path is not None and log_path.is_file():
            for line in log_path.read_text(encoding="utf-8").splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                text = str(entry.get("text", ""))
                if text:
                    self._lessons.append(text)
                    self._known.add(text.lower())

    def derive(
        self, *, history: list[dict], day: int, tick: int,
    ) -> list[str]:
        """Derive new lessons from conversation turns.

        `history` is turn dicts (role/content/author_name/day/tick),
        newest last. Returns only lessons derived for the first
        time — and appends each one to the lessons log, labelled
        derived, with its provenance. Nothing already derived is
        derived again.
        """
        # Lessons are about PEOPLE, not about the bots talking to
        # each other. Live 2026-11-05, 18:42 ET: ELLE derived
        # "'1568040268630855745' comes up often" and "'archetron'
        # comes up often" on all three bots. Two causes, both
        # fixed here. (1) Bot-authored messages are recorded as
        # role="user" turns (_note_seen in bot/bot.py — a seen
        # message is a turn, whoever spoke it), so the bots'
        # own words counted as user turns. Only human-authored
        # turns count now. (2) The repetition counter tokenized
        # raw "<@id>" markup left in turns for ids the registry
        # did not know (Caveman's, before he was registered), so
        # a 19-digit Discord id tokenized as a "word" — and
        # speaker names recur in nearly every attributed turn.
        # All-digit tokens and known person names/ids are never
        # topics.
        user_turns = [
            t for t in history
            if str(t.get("role", "")) == "user"
            and str(t.get("content", "")).strip()
            and not _is_bot_turn(t)
        ]
        candidates: list[tuple[str, str]] = []  # (text, rule)
        for turn in user_turns:
            content = str(turn["content"]).strip()
            author = str(turn.get("author_name", "") or "the user")
            pref = _PREFERENCE.search(content)
            if pref:
                verb, obj = pref.group(1).lower(), pref.group(2).strip(" .!?,;")
                candidates.append(
                    (f"{author} {verb}s {obj}", "preference")
                )
            if _CORRECTION.search(content):
                candidates.append(
                    (f"{author} corrected the record: {content[:120]}",
                     "correction")
                )
        counts: Counter[str] = Counter()
        for turn in user_turns:
            words = {
                w for w in _WORD.findall(str(turn["content"]).lower())
                if len(w) > 3 and w not in _STOPWORDS
                and not _is_noise_word(w)
            }
            counts.update(words)
        for word, count in counts.items():
            if count >= 3:
                candidates.append(
                    (f"'{word}' comes up often — a recurring topic",
                     "repetition")
                )
        new: list[str] = []
        for text, rule in candidates:
            if text.lower() in self._known:
                continue
            self._known.add(text.lower())
            self._lessons.append(text)
            new.append(text)
            self._write(ElleLesson(text=text, day=day, tick=tick, source=f"derived:{rule}"))
        return new

    def lessons(self) -> list[str]:
        """Lessons derived so far (loaded from disk + this run)."""
        return list(self._lessons)

    def append_lesson(self, lesson: ElleLesson) -> None:
        """Append one explicitly-derived lesson, labelled derived."""
        if lesson.text.lower() in self._known:
            return
        self._known.add(lesson.text.lower())
        self._lessons.append(lesson.text)
        self._write(lesson)

    def _write(self, lesson: ElleLesson) -> None:
        if self._log_path is None:
            return
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {
                "text": lesson.text,
                "day": lesson.day,
                "tick": lesson.tick,
                "source": lesson.source,
                "kind": "derived",
            },
            sort_keys=True,
        )
        with self._log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


# Backwards-compatible name: the live bot called it ElleSocket.
ElleSocket = ElleEngine
