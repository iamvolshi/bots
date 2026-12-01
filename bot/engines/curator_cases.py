"""Curator's subject-finding, on the transcript case crawler method.

The spec is skills/transcript-case-crawler/SKILL.md. The Curator reads the
user's own chat turns, newest first, within a budget, and names what each
turn is about. Darren's scope (Nov 23): the Curator holds only the user's
life: what the user is curious about, asks, and thinks. It never reads a
book, a chapter, a letter or any ingested source; a corpus topic becomes a
subject only when the user brings it up.

- A subject is a person, project, design, decision, dispute or open
  question with continuity across turns, not a one-off remark.
- One turn can feed several cases.
- EXPLICIT: the user named the subject ("tell me about the dog", "I like
  dogs"). GREY: the machine inferred it from the flow (a word the user
  keeps coming back to). When unsure, GREY rather than dropped.
- Shade is counted, not judged: the opening instance is shade 1; each
  independent supporting instance (a distinct turn, not the same words
  said again) darkens it by one. By the eighth support it is 9, black.
  A GREY case in the 8-9 band is fact.
- Counting never makes a folder from an inferred word (OCME-015-hack): a
  word the user keeps coming back to files only when the judge
  (curator_judge, the NIM_MODEL chat model, in tiers) says it is a subject.
  No judge, a judge that says no, or a judge that failed: the word waits,
  counted but with no folder and no GREY standing; weigh() returns it in
  `waiting` with the reason. A named subject never waits on the judge.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from .katie import SUBJECT_TURN, KatieKernel, KatieRecord

# The skill's run budget: 100 turns per run, newest first.
TURN_BUDGET = 100
SHADE_CEILING = 9
FACT_BAND = 8
# Shade bands for "material change" (curator.is_material): 1-3, 4-7, 8-9.
BAND_EDGES = (4, FACT_BAND)
EXPLICIT, GREY, FACT = "EXPLICIT", "GREY", "fact"

# Words that end a named subject.
_STOP = frozenset("""
a an the my your his her its our their this that these those some any every each
and but or nor so yet because if when while whether that which who whom whose
in on at for with from to of by into onto over under about as than then there here
is was are were be been being am do does did done have has had will would can could
should shall may might must not no yes it its me you him them us we they she he i
what why how where who whom really very just also too much many more most lot lots
thing things stuff something anything everything nothing
""".split())
# Never a subject on their own: pronouns and conversational filler.
_NOT_SUBJECT = _STOP | frozenset("""
yourself myself himself herself itself ourselves themselves everyone someone anyone
please thanks thank okay yeah hello hey tell know think want like said says say
going doing make made get got give gave take took come came look looked
""".split())

_END = r"(?=[?.!,;:\"()]|\s+(?:and|but|or|because|if|when|while|that|which|who|is|was|are|were|did|does|do|in|on|at|for|with|from|to)\b|$)"
# "about X" (tell me about, curious about, what about, how about...): a question.
_ABOUT = re.compile(r"\babout\s+(.+?)" + _END, re.IGNORECASE)
# "I like X" / "I really love X" / "I don't like X": an opinion.
_OPINION = re.compile(
    r"\bi\s+(?:really\s+|do\s+|don't\s+|do\s+not\s+|kind\s+of\s+)?"
    r"(?:like|love|hate|dislike|prefer|enjoy|adore|fear|miss)\s+(.+?)" + _END,
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-z][a-z'-]*")
_QUESTION_START = re.compile(r"^\s*(who|what|when|where|why|how|which|is|are|was|were|do|does|did|can|could|would|will|should)\b", re.I)


def singular(word: str) -> str:
    """dogs -> dog, puppies -> puppy; leaves glass, bus and is alone."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def name_subject(phrase: str) -> tuple[str, str] | None:
    """A named phrase -> (subject slug, the words as said), or None.

    "Frankenstein's dog" -> ("dog", "Frankenstein's dog"): the owner is a
    qualifier the entry keeps; the folder is the thing asked about.
    """
    said = phrase.strip().strip("'\"")
    words = said.lower().split()
    while words and words[0] in _STOP:
        words.pop(0)
    owned = [i for i, w in enumerate(words) if w.endswith(("'s", "s'"))]
    if owned:
        words = words[owned[-1] + 1:]
    words = [w.strip("'") for w in words if _WORD.fullmatch(w)][:3]
    while words and words[-1] in _STOP:
        words.pop()
    if not words or all(w in _NOT_SUBJECT for w in words):
        return None
    words[-1] = singular(words[-1])
    return "-".join(words), said


@dataclass(frozen=True)
class Instance:
    """One turn's support for a case: a pointer, never a copy of the turn."""

    event_id: str
    kid: int | None
    date: str
    kind: str  # "question", "opinion", "mention"
    said: str  # the words the user named it by
    named: bool  # the user named it (EXPLICIT) or the machine inferred it (GREY)


@dataclass
class Case:
    subject: str
    instances: list[Instance] = field(default_factory=list)
    judged: str = ""  # how an inferred case was settled ("" for a named one)

    @property
    def supports(self) -> int:
        """Independent supports beyond the opening instance."""
        return max(0, len(self.instances) - 1)

    @property
    def shade(self) -> int:
        return min(SHADE_CEILING, 1 + self.supports)

    @property
    def status(self) -> str:
        if any(i.named for i in self.instances):
            return EXPLICIT
        return FACT if self.shade >= FACT_BAND else GREY


class Judge(Protocol):
    """Settles what counting cannot: which inferred words are cases."""

    def judge(self, state: str, candidates: list[str]) -> list[str]: ...

    @property
    def name(self) -> str: ...


def user_turns(katie: KatieKernel, budget: int = TURN_BUDGET) -> list[KatieRecord]:
    """The user's own turns, newest first, within the run budget.

    Only turns: never a source, a folder, a question or bookkeeping.
    """
    turns = [e for e in katie.entries() if e.subject == SUBJECT_TURN and e.role == "user" and e.content.strip()]
    return list(reversed(turns))[:budget]


def _kind(text: str) -> str:
    return "question" if text.rstrip().endswith("?") or _QUESTION_START.match(text) else "mention"


def _date(record: KatieRecord) -> str:
    return datetime.fromtimestamp(record.tek_t, tz=timezone.utc).strftime("%Y-%m-%d")


# "My name is Darren" / "call me Darren": the user names themselves. The
# name is a subject the moment it is said, filed EXPLICIT like any named
# subject, so the person is an object in the record with its own KID
# (Darren, Dec 1: "my name should immediately be made an object").
_NAME_IS = re.compile(r"\b(?:my name is|call me|name's)\s+(.+?)" + _END, re.IGNORECASE)
# "I am Darren" / "I'm Darren": only a capitalized name counts, a proper
# name, never "I am tired".
_I_AM = re.compile(r"\bI(?:'m| am)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)")


def stated_name(text: str) -> str | None:
    """The name the user states for themselves in one turn, as said, or None."""
    for rx in (_NAME_IS, _I_AM):
        m = rx.search(text)
        if m:
            got = name_subject(m.group(1))
            if got:
                return got[1]
    return None


# Self-disclosures: durable facts the user states about themselves
# (Darren, Dec 1: "any input from the user that gives information about
# the user needs to instantly figure that shit out. Catalog it."). The
# person is the CRM's central object; a stated fact files on their
# folder the same pass, and a thing the fact names (a dog, an employer)
# files as its own object. Conservative by design: transient states
# ("I am tired", "I have a headache") are not facts about a person.
_TRANSIENT = frozenset("""
bit little lot mess wreck tired hungry sorry happy sad fine ok okay busy
late ready here back going looking trying thinking wondering asking saying
talking joking kidding headache cold fever question idea problem minute
second feeling dream cough flu pain cramp
""".split())

_RELATIONS = r"(?:dog|cat|wife|husband|partner|son|daughter|brother|sister|mom|dad|mother|father|friend|boss|band|company)"
_FACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bI (?:live|work|grew up|was born|am from|come from|moved to|moved)\b", re.I),
    re.compile(r"\bI(?:'m| am) \d{1,3}\b"),
    re.compile(r"\bI turned \d{1,3}\b", re.I),
    re.compile(r"\bmy birthday is\b", re.I),
    re.compile(r"\bI (?:play|drive|own|study|teach|build|collect|ride)\b", re.I),
    re.compile(r"\bI run (?:a|an|the|my|every|daily|on)\b", re.I),
    re.compile(r"\bI have (?:a|an) ([a-z]+)", re.I),
)
_ROLE = re.compile(r"\bI(?:'m| am) (?:a|an) ([a-z][a-z'-]*)", re.I)
_NAMED_RELATION = re.compile(
    r"\bmy " + _RELATIONS + r" (?:is )?(?:named |called )?(?-i:([A-Z][a-z]+))", re.I)
_WORK_ORG = re.compile(r"\bI work (?:at|for) ([A-Z][\w&'.]*(?: [A-Z][\w&'.]*)*)")


def _sentence_around(text: str, start: int, end: int) -> str:
    """The sentence a match sits in, trimmed: the fact in the user's words."""
    lo = max(text.rfind(c, 0, start) for c in ".?!") + 1
    hi = len(text)
    for c in ".?!":
        at = text.find(c, end)
        if at != -1:
            hi = min(hi, at)
    return " ".join(text[lo:hi].split())[:160]


def self_facts_in(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Durable facts the user states about themselves in one turn:
    (statement as said, named objects [(slug, said)])."""
    out: list[tuple[str, list[tuple[str, str]]]] = []
    seen: set[str] = set()

    def take(m: re.Match[str], objects: list[tuple[str, str]]) -> None:
        statement = _sentence_around(text, m.start(), m.end())
        key = statement.lower()
        if statement and key not in seen:
            seen.add(key)
            out.append((statement, objects))

    for m in _NAMED_RELATION.finditer(text):
        take(m, [(m.group(1).lower(), m.group(1))])
    for m in _WORK_ORG.finditer(text):
        got = name_subject(m.group(1))
        take(m, [(got[0], got[1])] if got else [])
    for rx in _FACT_PATTERNS:
        for m in rx.finditer(text):
            if m.lastindex and m.group(1).lower() in _TRANSIENT:
                continue  # "I have a headache" is a state, not a fact
            take(m, [])
    for m in _ROLE.finditer(text):
        if m.group(1).lower() not in _TRANSIENT:
            take(m, [])
    return out


def named_in(text: str) -> list[tuple[str, str, str]]:
    """Every subject the user named in one turn: (slug, said, kind)."""
    out: list[tuple[str, str, str]] = []
    name = stated_name(text)
    if name:
        # The person is the object: the folder takes the name they go by
        # (its first word); the full words as said ride the instance.
        out.append((name.split()[0].lower().strip("'\""), name, "mention"))
    for rx, kind in ((_OPINION, "opinion"), (_ABOUT, None)):
        for m in rx.finditer(text):
            got = name_subject(m.group(1))
            if got and all(got[0] != o[0] for o in out):
                out.append((got[0], got[1], kind or _kind(text)))
    return out


def _words(text: str) -> set[str]:
    words = (w.split("'")[0] for w in _WORD.findall(text.lower()))  # frankenstein's -> frankenstein
    return {singular(w) for w in words if len(w) >= 4 and w not in _NOT_SUBJECT}


@dataclass(frozen=True)
class Snapshot:
    """What the Curator reads from the record, taken in one quick pass.

    The user's turns (frozen records) and their KID numbers: everything
    find_cases needs, so the judge can run with no hold on the record."""

    turns: tuple[KatieRecord, ...]
    kids: dict[str, int | None]


def snapshot(katie: KatieKernel, budget: int = TURN_BUDGET) -> Snapshot:
    turns = tuple(user_turns(katie, budget))
    return Snapshot(turns, {t.event_id: katie.kid_number(t.kid) for t in turns})


def shade_band(shade: int) -> int:
    return sum(shade >= e for e in BAND_EDGES)


def find_cases(katie: KatieKernel, judge: Judge | None = None) -> list[Case]:
    """The user's cases, by the case crawler method. Deterministic but for the judge."""
    return cases_in(snapshot(katie), judge)


def cases_in(snap: Snapshot, judge: Judge | None = None) -> list[Case]:
    """find_cases over a snapshot: reads no record, so it may run unlocked."""
    return weigh(snap, judge)[0]


def weigh(snap: Snapshot, judge: Judge | None = None) -> tuple[list[Case], dict[str, str]]:
    """(cases that file, waiting word -> why it waits). Reads no record."""
    turns = list(snap.turns)
    cases: dict[str, Case] = {}
    seen: dict[str, set[str]] = {}  # subject -> the words already counted (independence)

    def add(subject: str, record: KatieRecord, kind: str, said: str, named: bool) -> None:
        # Independence: the same words said again are not a second
        # support. A fact's unit is its statement (one turn can state
        # two facts); anything else counts by the turn's words.
        said_key = (" ".join(said.lower().split()) if kind == "fact"
                    else " ".join(record.content.lower().split()))
        if said_key in seen.setdefault(subject, set()):
            return  # the same words said again: not an independent support
        seen[subject].add(said_key)
        case = cases.setdefault(subject, Case(subject))
        case.instances.append(Instance(record.event_id, snap.kids.get(record.event_id),
                                       _date(record), kind, said, named))

    # Named subjects: the user declared them, so one turn is enough.
    for t in turns:
        for slug, said, kind in named_in(t.content):
            add(slug, t, kind, said, True)
    # Self-disclosures: durable facts about the speaker file on the
    # person's folder (the CRM's central object), and a thing a fact
    # names files as its own object. The person is the newest stated
    # name, or "user" until they introduce themselves; when the name
    # arrives, the name folder carries every fact said before it.
    person = "user"
    for t in turns:  # newest first: the current speaker's name
        name = stated_name(t.content)
        if name:
            person = name.split()[0].lower().strip("'\"")
            break
    for t in turns:
        for statement, objects in self_facts_in(t.content):
            add(person, t, "fact", statement, True)
            for slug, said in objects:
                add(slug, t, "mention", said, True)
    # Inferred: a word the user keeps coming back to, across turns.
    counts: dict[str, list[KatieRecord]] = {}
    for t in turns:
        for w in _words(t.content):
            counts.setdefault(w, []).append(t)
    flows = sorted(w for w, ts in counts.items()
                   if len({" ".join(x.content.lower().split()) for x in ts}) >= 2)
    # A word already a named case just adds support there.
    for w in [w for w in flows if w in cases]:
        for t in counts[w]:
            add(w, t, _kind(t.content), w, False)
    inferred = [w for w in flows if w not in cases]
    kept: list[str] = []
    how = "not judged (no judge configured)"
    if inferred and judge is not None:
        state = "\n".join(f"- {t.content}" for t in reversed(turns))
        try:
            kept, how = judge.judge(state, inferred), f"judged by {judge.name}"
        except Exception as exc:  # a failed judge files nothing; the word waits
            # A failed judge files nothing: the words wait (OCME-015-hack).
            # The reason rides along (OCME-001-hack): the tier and the cause.
            why = " ".join(str(exc).split())[:240]
            how = f"not judged ({judge.name} failed: {type(exc).__name__}" + (f": {why})" if why else ")")
    for w in kept:
        for t in reversed(counts[w]):  # oldest first, so the opening instance is the first said
            add(w, t, _kind(t.content), w, False)
        cases[w].judged = how
    # Not kept: counted, no folder. "judged by X" with no yes means the judge said no.
    waiting = {w: (how if not how.startswith("judged by") else f"{how}: not a subject")
               for w in inferred if w not in kept}
    for c in cases.values():
        c.instances.sort(key=lambda i: (i.date, i.kid if i.kid is not None else -1))
    return sorted(cases.values(), key=lambda c: c.subject), waiting


_POINTER = re.compile(r"\(turn KID [^,()]*, ([^()\s]+)\)$")


def pointers(content: str) -> list[str]:
    """The event ids a case file's entries point at, in order, once each.

    Reads the lines case_file writes ("... (turn KID 31, <event id>)"); a
    folder written by an older rule has none, and answers []."""
    out: list[str] = []
    for line in content.splitlines():
        m = _POINTER.search(line.strip())
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def case_file(case: Case) -> str:
    """The case file, on the skill's template: dated pointers, never copies."""
    dates = [i.date for i in case.instances]
    lines = [
        f"# {case.subject}",
        f"- Status: {case.status}",
        f"- Shade: {case.shade} of {SHADE_CEILING}",
        "- State: open",
        f"- Sources: chat, {min(dates)} to {max(dates)}",
    ]
    if case.judged:
        lines.append(f"- Inferred: {case.judged}")
    lines += ["", "## Entries"]
    for i in case.instances:
        what = {"question": "curious, asked about", "opinion": "opinion on", "mention": "mentioned", "fact": "stated"}[i.kind]
        lines.append(f"- {i.date}: {what} {i.said} (turn KID {i.kid}, {i.event_id})")
    asked = [i for i in case.instances if i.kind == "question"]
    if asked:
        lines += ["", "## Open items"]
        lines += [f"- {i.date}: question asked (turn KID {i.kid})" for i in asked]
    return "\n".join(lines)
