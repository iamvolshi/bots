"""ELLE's questions: one folder per open question, worked in sectioned reasoning.

Darren, Nov 22: "Each question gets a folder. The folder name is the
question itself. Inside of that folder are the observations, concerns,
scratch pad, ideas." And: the model reasons over what ELLE gives it, in
sections, "encapsulated and separated somehow, otherwise they're going to
bleed all in together."

What this module does:
- Opens a question from each GRAY candidate (held, under the threshold:
  the weight is the flag). The question names the candidate; the user's
  life only, since ELLE derives from user turns and never from a book.
- Files each question as a KATIE folder entry (subject elle-question-<n>,
  its own KID at birth). A change (a new state, new working material, a
  close) is a NEW folder entry whose `supersedes` names the one it
  replaces; the old one is never edited.
- Builds ONE reasoning request with one sealed section per open question,
  and reads the model's reply back section by section: a section's state
  and material only ever come from that section's own block. The state is
  the model's word, one of the flow below, or nothing.

The state is never derived here: no verdict maps to a state, and a
question no reply has named a state for has none (null).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Callable

from .katie import QUESTION_PREFIX, KatieKernel, KatieRecord
from .tempe import TempeSocket

# Darren's flow (Nov 22), with "confirmed" between consideration and answer.
FLOW = ("rumor", "suspicion", "opinion", "consideration", "confirmed", "answer")
# The working material inside a folder, in the order the page shows it.
MATERIAL = ("observations", "concerns", "scratch", "ideas")
_LABELS = {"observations": "OBSERVATIONS", "concerns": "CONCERNS", "scratch": "SCRATCH PAD", "ideas": "IDEAS"}

# One reasoning call covers at most this many questions.
MAX_SECTIONS = 5

SYSTEM_PROMPT = (
    "You are ELLE's reasoning step. Each section below is one open question "
    "about the user, sealed from the others. Work each section alone: never "
    "carry an angle, a fact or a conclusion from one section into another. "
    "For every section, reply with its own block, in its own markers, and "
    "nothing outside the blocks."
)

# A reasoning request in, the model's reply out; raises on a failed call.
Reasoner = Callable[[str], str]


@dataclass
class Question:
    """One open (or closed) question, as its newest folder entry holds it."""

    number: int
    question: str
    source: str  # the GRAY candidate it was opened from
    rule: str
    state: str | None = None
    material: dict[str, list[str]] = field(default_factory=lambda: {k: [] for k in MATERIAL})
    closed: str | None = None  # why it left the open pile ("superseded", "answered")
    record: KatieRecord | None = None
    versions: int = 1

    @property
    def section_id(self) -> str:
        return f"q{self.number}"

    def content(self) -> str:
        return json.dumps(
            {
                "question": self.question, "source": self.source, "rule": self.rule,
                "state": self.state, "material": self.material, "closed": self.closed,
            },
            sort_keys=True, ensure_ascii=False,
        )


def question_text(candidate: str) -> str:
    """The folder's name: the candidate, asked."""
    return f"Is it so: {candidate.rstrip(' .!?')}?"


def questions_in(katie: KatieKernel) -> list[Question]:
    """Every question in the record, newest folder entry standing, open order."""
    out: dict[int, Question] = {}
    for e in katie.entries():
        if not e.subject.startswith(QUESTION_PREFIX):
            continue
        try:
            number = int(e.subject[len(QUESTION_PREFIX):])
            data = json.loads(e.content)
        except (ValueError, TypeError):
            continue
        q = Question(
            number=number, question=str(data.get("question", "")), source=str(data.get("source", "")),
            rule=str(data.get("rule", "")), state=data.get("state") if data.get("state") in FLOW else None,
            material={k: [str(x) for x in (data.get("material") or {}).get(k, [])] for k in MATERIAL},
            closed=data.get("closed"), record=e,
        )
        prior = out.get(number)
        q.versions = prior.versions + 1 if prior else 1
        out[number] = q
    return [out[n] for n in sorted(out)]


def _write(katie: KatieKernel, tempe: TempeSocket, q: Question, reason: str) -> Question:
    prior = q.record
    q.record = katie.register_question(
        stamp=tempe.stamp(), number=q.number, content=q.content(), reason=reason,
        evidence=[q.source], supersedes=prior.event_id if prior else None,
    )
    if prior is not None:
        q.versions += 1
    return q


def open_questions(katie: KatieKernel, tempe: TempeSocket, held: list[tuple[str, str]]) -> list[Question]:
    """Open a folder for each held candidate with none; close any whose candidate is no longer held.

    `held` is ELLE's GRAY pile: (candidate text, source rule). Returns the
    questions opened or closed by this call.
    """
    changed: list[Question] = []
    existing = questions_in(katie)
    by_source = {q.source.lower(): q for q in existing if q.closed is None}
    held_keys = {text.lower() for text, _rule in held}
    for q in by_source.values():
        if q.source.lower() not in held_keys:
            # The candidate left the pile (a learned lesson superseded it):
            # the question leaves the open pile too. It can open again.
            q.closed = "superseded"
            changed.append(_write(katie, tempe, q, f"ELLE closed question {q.number}: its candidate was superseded"))
    number = max((q.number for q in existing), default=0)
    for text, rule in held:
        if text.lower() in by_source:
            continue
        number += 1
        q = Question(number=number, question=question_text(text), source=text, rule=rule)
        changed.append(_write(katie, tempe, q, f"ELLE opened question {number}: {q.question}"))
        by_source[text.lower()] = q
    return changed


def open_pile(katie: KatieKernel) -> list[Question]:
    return [q for q in questions_in(katie) if q.closed is None]


def reasoning_request(questions: list[Question]) -> str:
    """One request, one sealed section per question, its own angles only."""
    parts = [
        "Reply format, once per section, inside that section's markers:",
        "=== <id> ===",
        "STATE: one of " + ", ".join(FLOW),
        "OBSERVATIONS: ...",
        "CONCERNS: ...",
        "SCRATCH PAD: ...",
        "IDEAS: ...",
        "=== END <id> ===",
        "",
    ]
    for q in questions:
        sid = q.section_id
        parts.append(f"=== SECTION {sid} ===")
        parts.append(f"QUESTION: {q.question}")
        parts.append(f"WHERE IT CAME FROM: the {q.rule.removeprefix('derived:')} rule held '{q.source}' under the threshold")
        parts.append(f"STATE NOW: {q.state or 'none yet'}")
        for k in MATERIAL:
            for line in q.material[k]:
                parts.append(f"{_LABELS[k]} SO FAR: {line}")
        parts.append(f"=== END SECTION {sid} ===")
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


_FIELD = re.compile(r"^(STATE|OBSERVATIONS|CONCERNS|SCRATCH PAD|IDEAS):\s*(.*)$")
_BY_LABEL = {v: k for k, v in _LABELS.items()}


def read_sections(reply: str, ids: list[str]) -> dict[str, dict]:
    """Each section's block, read on its own: {id: {state, material}}.

    A block is the text between `=== <id> ===` and `=== END <id> ===`.
    Nothing outside a block, and nothing from another block, is read for
    it. A missing block, or a state not in the flow, gives no state.
    """
    out: dict[str, dict] = {}
    for sid in ids:
        m = re.search(rf"^=== {re.escape(sid)} ===\s*$(.*?)^=== END {re.escape(sid)} ===\s*$", reply, re.M | re.S)
        if not m:
            continue
        state: str | None = None
        material: dict[str, list[str]] = {k: [] for k in MATERIAL}
        for line in m.group(1).splitlines():
            f = _FIELD.match(line.strip())
            if not f:
                continue
            key, value = f.group(1), f.group(2).strip()
            if key == "STATE":
                word = value.lower().strip(" .")
                state = word if word in FLOW else None
            elif value:
                material[_BY_LABEL[key]].append(value)
        out[sid] = {"state": state, "material": material}
    return out


@dataclass
class Reasoning:
    """The last reasoning pass: what the model received, and what it changed."""

    request: str
    changed: list[int]


def reason(katie: KatieKernel, tempe: TempeSocket, reasoner: Reasoner) -> Reasoning | None:
    """One sectioned reasoning call over the open pile; KATIE appends each change."""
    pile = open_pile(katie)[:MAX_SECTIONS]
    if not pile:
        return None
    request = reasoning_request(pile)
    try:
        reply = reasoner(request)
    except Exception as exc:  # the call gave nothing: no state changes
        logging.getLogger("elle").warning("ELLE reasoning failed; the questions stay as they are: %s", exc)
        return Reasoning(request=request, changed=[])
    sections = read_sections(reply if isinstance(reply, str) else "", [q.section_id for q in pile])
    changed: list[int] = []
    for q in pile:
        got = sections.get(q.section_id)
        if got is None:
            continue
        new_state = got["state"] if got["state"] is not None else q.state
        added = {k: [x for x in got["material"][k] if x not in q.material[k]] for k in MATERIAL}
        if new_state == q.state and not any(added.values()):
            continue
        q.state = new_state
        for k in MATERIAL:
            q.material[k].extend(added[k])
        if q.state == "answer":
            q.closed = "answered"
        _write(katie, tempe, q, f"ELLE worked question {q.number}: state {q.state or 'none'}")
        changed.append(q.number)
    return Reasoning(request=request, changed=changed)


def make_reasoner(route, reply_fn=None) -> Reasoner:
    """The reasoner on the ELLE route; tests pass a stub (never a live model)."""
    if reply_fn is None:
        from ..model import sync_reply_fn
        from .elle_judgment import JUDGMENT_MAX_TOKENS, JUDGMENT_TIMEOUT_S

        reply_fn = sync_reply_fn(max_tokens=JUDGMENT_MAX_TOKENS, timeout_s=JUDGMENT_TIMEOUT_S)

    def reasoner(request: str) -> str:
        return reply_fn(route, request, [], SYSTEM_PROMPT, "")

    return reasoner
