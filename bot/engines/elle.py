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
wired here (2026-11-19, engines/elle_judgment.py): with an ELLE
route configured, every NEW candidate the rules derive is judged by
the model before it becomes a lesson:
- CONCLUDED: it becomes a lesson, exactly as before, logged with
  "verdict": "concluded".
- REJECTED: discarded, never a lesson; logged "rejected" so it is
  known and never derived or judged again.
- GRAY: held, never a lesson; logged "gray", known, never injected.
  It stays grey: re-judgment and maturity are the real ELLE's slow
  path, not built here.
- A failed call: the candidate stays unjudged (not appended, not
  known) and is derived and judged again on the next turn.
With no ELLE route (ELLE_PROVIDER unset) derive() runs the rules
only and appends every new candidate, as v1 did.

Standing (Darren, Nov 21): ELLE reasons about beliefs, not only
lessons, on every turn, and tells KATIE what to change; KATIE owns the
KIDs and makes the change on the record, by appending. ELLE never
writes the record herself.
- Supersession: when a learned preference reverses an earlier one by
  the same person on the same thing ("I love X", later "I hate X"),
  the earlier turn is a superseded belief. ELLE asks KATIE to revoke
  it (supersessions) and marks the old lesson superseded in her own
  log (supersede), so it is no longer a lesson. The lesson log stays
  append-only: the old lesson's line stays, a "superseded" line follows.
- Known sources: a source record below its source type's trust (a book
  enters at 8) is promoted to it (source_promotions).
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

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
    # The judgment's verdict ("concluded" / "rejected" / "gray"), or None
    # for a lesson no judgment ran on (rules-only, or an explicit lesson).
    verdict: str | None = None


# Judgment calls one derive() may make. The rest of the new candidates
# stay unjudged (and unknown) and are judged on later turns.
MAX_JUDGMENTS_PER_CALL = 3
# Seconds of judging one derive() may start new calls in. With the 20s
# judgment timeout a turn waits at most about twice this (the Discord bot
# waits on it inside its event loop). The judgment stays inline here on
# purpose, not on a background thread: the engine's log and in-memory
# state have a single writer, and a second thread judging would race
# the record.
JUDGMENT_BUDGET_S = 20.0

# Verdicts that make a lesson. A logged entry with no verdict predates
# judgment (or ran rules-only): it was a lesson by construction.
_LEARNED = (None, "concluded")

# Preference verbs by polarity: a reversal flips the sign.
_POSITIVE = frozenset({"like", "love", "prefer", "enjoy", "adore"})
_NEGATIVE = frozenset({"hate", "dislike"})


def _polarity(verb: str) -> int:
    return 1 if verb in _POSITIVE else -1 if verb in _NEGATIVE else 0


@dataclass(frozen=True)
class Supersession:
    """A belief a newer lesson supersedes: what ELLE asks KATIE to revoke."""

    event_id: str  # the earlier turn that held the old belief
    old_lesson: str
    new_lesson: str

    @property
    def reason(self) -> str:
        return f"ELLE: superseded by the lesson '{self.new_lesson}' (was '{self.old_lesson}')"


@dataclass(frozen=True)
class Promotion:
    """A thing ELLE asks KATIE to promote, to a new standing."""

    event_id: str
    authority: int
    reason: str


def source_promotions(sources: list[dict], type_authority: dict[str, int]) -> list[Promotion]:
    """Known sources below their type's trust go up to it.

    `sources` are dicts with event_id, source_type, state, authority (the
    standing now). A revoked source stays revoked: ELLE does not undo a
    revocation by promoting it.
    """
    out = []
    for s in sources:
        target = type_authority.get(str(s.get("source_type", "")))
        if target is None or s.get("state") == "REVOKED" or int(s.get("authority", 0)) >= target:
            continue
        out.append(Promotion(
            event_id=str(s["event_id"]), authority=target,
            reason=(f"ELLE: a known source ({s['source_type']}) stands at {target}; "
                    f"promoted from {s['authority']}"),
        ))
    return out


class ElleEngine:
    """ELLE learning-loop port. Append-only, derived only."""

    def __init__(
        self, log_path: Path | None = None,
        judge: Callable[[str, str], str] | None = None,
    ) -> None:
        """`judge(text, rule)` returns CONCLUDED / REJECTED / GRAY or raises
        (elle_judgment.make_judge); None runs the rules only."""
        self._log_path = log_path
        self._judge = judge
        self._lessons: list[str] = []
        self._known: set[str] = set()
        # GRAY candidates: held under the threshold, never lessons. Each is an
        # open question (engines/elle_questions.py): (text, source rule).
        self._held: list[tuple[str, str]] = []
        if log_path is not None and log_path.is_file():
            for line in log_path.read_text(encoding="utf-8").splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                text = str(entry.get("text", ""))
                if not text:
                    continue
                # Every judged candidate is known (never judged again);
                # only a concluded one (or one from before judgment) is a lesson.
                self._known.add(text.lower())
                if entry.get("verdict") in _LEARNED:
                    self._lessons.append(text)
                elif entry.get("verdict") == "gray":
                    self._held.append((text, str(entry.get("source", ""))))
                elif entry.get("verdict") == "superseded":
                    self._lessons = [t for t in self._lessons if t != text]
                    self._held = [h for h in self._held if h[0] != text]
                    self._known.discard(text.lower())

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
        tried: set[str] = set()  # one judgment per candidate per call
        judged = 0
        started = time.monotonic()
        for text, rule in candidates:
            key = text.lower()
            if key in self._known or key in tried:
                continue
            tried.add(key)
            source = f"derived:{rule}"
            if self._judge is None:
                # Rules-only ELLE: every new candidate is a lesson, as in v1.
                self._known.add(key)
                self._lessons.append(text)
                new.append(text)
                self._write(ElleLesson(text=text, day=day, tick=tick, source=source))
                continue
            # At most MAX_JUDGMENTS_PER_CALL calls per turn; the rest wait,
            # unjudged and unknown, for the next turn.
            if judged >= MAX_JUDGMENTS_PER_CALL or time.monotonic() - started >= JUDGMENT_BUDGET_S:
                break
            judged += 1
            try:
                verdict = self._judge(text, rule)
            except Exception as exc:  # the call gave no verdict
                # Unjudged: not a lesson, not known; judged again next turn.
                # The model is failing: the other candidates wait for the
                # next turn too, so one turn pays for one failed call.
                logging.getLogger("elle").warning("ELLE judgment failed; this turn's candidates stay unjudged: %s", exc)
                break
            self._known.add(key)
            if verdict == "CONCLUDED":
                self._lessons.append(text)
                new.append(text)
                self._write(ElleLesson(text=text, day=day, tick=tick, source=source, verdict="concluded"))
            elif verdict == "REJECTED":
                self._write(ElleLesson(text=text, day=day, tick=tick, source=source, verdict="rejected"))
            else:
                self._held.append((text, source))
                self._write(ElleLesson(text=text, day=day, tick=tick, source=source, verdict="gray"))
        return new

    def supersessions(self, *, history: list[dict]) -> list[Supersession]:
        """Beliefs a learned lesson supersedes, in this history.

        `history` is turn dicts with event_id (revoked turns already left
        out). A user turn's preference ("I love X") is superseded by a
        later turn of the same person reversing it ("I hate X") when the
        later preference is a learned lesson. Every turn is reasoned over,
        not only the new one.
        """
        found: list[Supersession] = []
        held: dict[tuple[str, str], tuple[str, str, int]] = {}  # (author, obj) -> (event_id, lesson, sign)
        learned = {text.lower() for text in self._lessons}
        for turn in history:
            if str(turn.get("role", "")) != "user" or _is_bot_turn(turn):
                continue
            pref = _PREFERENCE.search(str(turn.get("content", "")).strip())
            if not pref:
                continue
            author = str(turn.get("author_name", "") or "the user")
            verb, obj = pref.group(1).lower(), pref.group(2).strip(" .!?,;")
            lesson = f"{author} {verb}s {obj}"
            sign = _polarity(verb)
            key = (author.lower(), obj.lower())
            prior = held.get(key)
            if prior is not None and sign != prior[2] and lesson.lower() in learned and turn.get("event_id"):
                found.append(Supersession(event_id=prior[0], old_lesson=prior[1], new_lesson=lesson))
            if turn.get("event_id"):
                held[key] = (str(turn["event_id"]), lesson, sign)
        return found

    def supersede(self, old: str, new: str, *, day: int, tick: int) -> None:
        """Mark a lesson superseded: it is no longer a lesson. Appended, never edited."""
        if old not in self._lessons and old not in [h[0] for h in self._held]:
            return
        self._lessons = [t for t in self._lessons if t != old]
        # A held candidate a learned lesson reverses leaves the pile too.
        self._held = [h for h in self._held if h[0] != old]
        # Unknown again: said again later, it can be learned again.
        self._known.discard(old.lower())
        self._write(ElleLesson(text=old, day=day, tick=tick, source=f"superseded by: {new}", verdict="superseded"))

    def held(self) -> list[tuple[str, str]]:
        """GRAY candidates still held: (text, source rule). Never lessons."""
        return list(self._held)

    def lessons(self) -> list[str]:
        """Lessons derived so far (loaded from disk + this run): concluded
        ones only; rejected and grey candidates are never lessons."""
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
        row = {
            "text": lesson.text,
            "day": lesson.day,
            "tick": lesson.tick,
            "source": lesson.source,
            "kind": "derived",
        }
        if lesson.verdict is not None:
            row["verdict"] = lesson.verdict
        line = json.dumps(row, sort_keys=True)
        with self._log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


# Backwards-compatible name: the live bot called it ElleSocket.
ElleSocket = ElleEngine
