"""ARCHETRON engine loop — the engines, in order, persona-independent.

Loop (ARCHE directing):
    TEMPE -> KATIE -> ERIE -> ELLE -> model call
    1. TEMPE stamps the message with time (day is the only constant;
       the tick now survives restarts — see tempe.py).
    2. ERIE retrieves from the DURABLE K-record pool, with
       provenance, or cannot-answer.
    3. KATIE registers the turn at birth: a real KID, a hash-chained
       append-only entry, trust on the 0.0-1.0 grid.
    4. ELLE derives lessons from the pool (deterministic rules),
       appended separately, labelled derived, never rewriting.
    5. ARCHE (this module) builds the engine-context block and hands
       it to the model with the persona's system prompt.

This loop does NOT depend on which persona is loaded. A new persona
cartridge from the forge runs on this same loop, unchanged.

Boot / resume / exit-append (the bar for this repo):
- boot(): the kernel is born once (or its KID reloaded), the tick
  is loaded, the chain is verified, and the record is read back —
  prior turns and lessons are in memory before the first reply.
- exit_append(): on shutdown, a session record is appended, so a
  restart knows the last run ended cleanly and when.
- A restart resumes: same KID, same tick run, same record. Nothing
  is rewritten; the file only grows.

Honest status (2026-11-23):
- TEMPE: REAL, in this bot, as a Python port of the N-10T Rust
  doctrine (see tempe.py), now with a persistent tick. The Rust
  kernel itself has no CLI/FFI surface, so the port is the seam
  the kernel plugs into later.
- KATIE: REAL PORT (see katie.py) — KID minted at birth, hash
  chain per store.rs, append-only JSONL, fail closed, verify on
  boot. Not the Rust kernel (no Postgres, one global chain per
  file, k_end never closed) — the deviations are labelled there.
- ERIE: REAL MINIMAL PORT (see erie.py) — deterministic retrieval
  over the durable K-record, with provenance, explicit
  cannot-answer. Not the full volshi-ai/ERIE engine.
- ELLE: REAL MINIMAL PORT (see elle.py) — derive() implemented
  with deterministic rules; lessons appended, labelled derived.
  The CognitiveProvider judgment step is wired (2026-11-19,
  elle_judgment.py): with an ELLE route configured, one model
  call judges each new candidate before it becomes a lesson.
  ELLE also opens one folder per open question (elle_questions.py).
- The model call itself is still a model (Meta Spark Contributor).
  The engines direct, stamp, register, retrieve and record around
  it — they are not the model, and the model is not them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .elle import ElleEngine, source_promotions
from . import elle_questions
from .erie import ErieResult, ErieRetriever
from .katie import (
    BIOGRAPHY_PREFIX, SOURCE_SUBJECT_PREFIXES, SOURCE_TYPE_AUTHORITY, SOURCE_TYPE_DEFAULT, STATE_MATURE,
    SUBJECT_TURN, KatieError, KatieKernel, KatieRecord,
)
from .tempe import TempeSocket, TempeStamp
from . import engine_block
from ..known_persons import identity_block, known_persons_text


@dataclass
class ResumeInfo:
    """What boot() found in the record."""

    kid: str
    turns_total: int
    channels: dict[int, int]  # channel_id -> turn count
    lessons: list[str]
    last_tick: int
    chain_ok: bool
    chain_detail: str
    torn_dropped: int
    sessions: int


@dataclass
class EngineContext:
    """Everything the model gets to see about the engine pass."""

    stamp: TempeStamp
    record: KatieRecord
    erie: ErieResult
    lessons: list[str] = field(default_factory=list)
    # Speaker attribution (2026-11-05 bot-to-bot fix): the model
    # must always know who it is, who is speaking, and who was
    # addressed — a bare message once made ARCHETRON ask "start
    # chatting with who?" about Elara's own words to him.
    self_name: str = ""
    self_description: str = ""
    addressee_names: tuple[str, ...] = ()
    # The name the user stated for themselves in the record, when they
    # have: the speaker is named from the record, not the channel label.
    user_name: str = ""
    # Durable facts the speaker stated about themselves, newest first:
    # (statement in their words, the turn's KID number). The record is
    # the CRM; every model reads the same facts from the same block.
    speaker_facts: tuple[tuple[str, int | None], ...] = ()
    # The KID number of this message (KATIE's kidmap); None = a legacy line.
    kid_number: int | None = None
    # KATIE's facts about each ERIE hit, by event id (KID number, subject, authority).
    hit_meta: dict[str, engine_block.HitMeta] = field(default_factory=dict)

    def erie_text(self) -> str:
        """The ERIE section exactly as it goes into the model (POST /chat
        returns it as the ERIE injection; nothing else of the prompt)."""
        return engine_block.erie_text(self.erie, self.record.content, self.hit_meta)

    def to_text(self) -> str:
        """The engine block, as laws (engine_block.py), sent as a system message.

        Darren's rule (2026-11-11): no bot prints a full KID or event
        id in chat. The block names a KID by its number and never
        carries a full tag or event id, so the model cannot echo one.
        """
        lines = [engine_block.HEAD]
        if self.self_name:
            lines.append(
                identity_block(
                    self_name=self.self_name,
                    self_description=self.self_description,
                    speaker_id=self.record.author_id,
                    speaker_display=self.user_name or self.record.author_name,
                    addressee_names=self.addressee_names,
                    speaker_named=bool(self.user_name),
                )
            )
        if self.speaker_facts:
            who = self.user_name or "the speaker"
            facts = "\n".join(
                f"- \"{statement}\" (turn KID {kid})" if kid is not None else f"- \"{statement}\""
                for statement, kid in self.speaker_facts
            )
            lines.append(
                f"KNOWN ABOUT {who.upper()} (facts they stated about "
                f"themselves, in their words, from the record):\n{facts}\n"
                "Use these plainly when they bear on the question. They "
                "are known, not guesses; never say you do not know what "
                "is listed here."
            )
        lines.append(engine_block.ARCHE_LAW)
        lines.append(
            engine_block.tempe_text(
                absolute_day=self.stamp.absolute_day,
                year=self.stamp.year,
                day_of_year=self.stamp.day_index + 1,
                year_length=self.stamp.year_length,
                remainder_day=self.stamp.is_remainder_day,
                tick=self.stamp.tick,
            )
        )
        lines.append(
            engine_block.katie_text(self.kid_number, self.record.kid, self.record.authority)
        )
        lines.append(known_persons_text())
        lines.append(self.erie_text())
        lines.append(engine_block.elle_text(self.lessons))
        return "\n\n".join(lines)


@dataclass
class EngineLoop:
    """One engine loop, owned by ARCHE. Persona-independent.

    data_dir is per-persona: data/<persona-slug>/ holds the
    K-record, the KID state, the TEMPE tick state, and the
    lessons log. Two personas never share a record.
    """

    data_dir: Path
    # ELLE's judgment (engines/elle_judgment.py): None runs ELLE rules-only.
    elle_judge: Callable[[str, str], str] | None = None
    # ELLE's sectioned reasoning over her open questions (elle_questions.py):
    # None opens and files the questions but never reasons over them.
    elle_reasoner: Callable[[str], str] | None = None
    # The last reasoning request as the model received it (None: none yet).
    last_reasoning: str | None = field(default=None, init=False)
    # What ELLE did with her open questions on the last turn (None: no turn yet).
    last_question_work: dict | None = field(default=None, init=False)
    tempe: TempeSocket = field(init=False)
    katie: KatieKernel = field(init=False)
    erie: ErieRetriever = field(init=False)
    elle: ElleEngine = field(init=False)

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.tempe = TempeSocket(state_path=self.data_dir / "tempe-state.json")
        self.katie = KatieKernel(data_dir=self.data_dir)
        self.erie = ErieRetriever()
        self.elle = ElleEngine(log_path=self.data_dir / "elle-lessons.jsonl", judge=self.elle_judge)

    # -- lifecycle ---------------------------------------------------

    def boot(self) -> ResumeInfo:
        """ARCHE boot, once: KID, tick, chain, resume.

        Raises KatieError if the chain is tampered — fail closed.
        """
        kid = self.katie.boot(birth_tick=self.tempe.tick)
        ok, detail = self.katie.verify_chain()
        if not ok:
            raise KatieError(f"K-record failed verification: {detail}")
        turns = self.katie.turns()
        channels: dict[int, int] = {}
        for turn in turns:
            channels[turn.channel_id] = channels.get(turn.channel_id, 0) + 1
        return ResumeInfo(
            kid=kid.tag,
            turns_total=len(turns),
            channels=channels,
            lessons=self.elle.lessons(),
            last_tick=self.tempe.tick,
            chain_ok=ok,
            chain_detail=detail,
            torn_dropped=self.katie.torn_dropped,
            sessions=len(self.katie.sessions()),
        )

    def exit_append(self, reason: str = "clean shutdown") -> KatieRecord:
        """Append the exit record. Call on shutdown, before exit."""
        stamp = self.tempe.stamp()
        return self.katie.register_session(stamp=stamp, reason=reason)

    def resume_turns(
        self, channel_id: int, limit: int = 8
    ) -> list[dict]:
        """Last turns in a channel, as short-term history seeds.

        A revoked turn has no more bearing on the prompt (Darren, Nov 21):
        it is left out here, and stays in the record for audit.
        """
        revoked = self.katie.revoked()
        turns = [t for t in self.katie.turns(channel_id) if t.event_id not in revoked][-limit:]
        return [
            {
                "role": t.role,
                "content": t.content,
                "speaker": t.author_name,
                # Which persona voice spoke, so the model can tell one
                # voice's turns from another's instead of echoing them.
                "register": t.register,
                "day": t.day,
                "tick": t.tick,
            }
            for t in turns
            if t.role in ("user", "assistant") and t.content
        ]

    # -- per-message loop --------------------------------------------

    def _pool(self, channel_id: int | None = None, register: str | None = None) -> list[dict]:
        """ERIE's pool: turns plus source texts (the novel), record order.

        Source records ride every channel's pool. Turn history
        (katie.turns) stays turns only. A revoked entry is not in the
        pool at all: ERIE never serves it (Darren, Nov 21).

        A persona biography is served only to its own register (Darren,
        Nov 22): asked about itself, a voice looks to its own biography,
        never another's. With no register, no biography is in the pool.
        """
        revoked = self.katie.revoked()
        own = f"{BIOGRAPHY_PREFIX}{register}" if register else None

        def is_source(e: KatieRecord) -> bool:
            if e.subject.startswith(BIOGRAPHY_PREFIX):
                return e.subject == own
            return e.subject.startswith(SOURCE_SUBJECT_PREFIXES)

        records = [
            e for e in self.katie.entries()
            if e.event_id not in revoked
            and (
                is_source(e)
                or (
                    e.subject == SUBJECT_TURN
                    and (channel_id is None or e.channel_id == channel_id)
                )
            )
        ]
        return [
            {
                "content": t.content,
                "day": t.day,
                "tick": t.tick,
                "kid": t.kid,
                "event_id": t.event_id,
                "author_name": t.author_name,
                # Which persona voice spoke, so a hit names its voice.
                "register": t.register,
            }
            for t in records
            if t.content
        ]

    def run(
        self,
        *,
        user_text: str,
        channel_id: int,
        trigger: str,
        author_id: int | None = None,
        author_name: str = "",
        self_name: str = "",
        self_description: str = "",
        addressee_names: tuple[str, ...] = (),
        register: str | None = None,
    ) -> EngineContext:
        """Run one message through the engines, in order.

        `register` is the speaking persona voice (the connector's); ERIE
        then also reads that voice's own biography. None: no biography.
        """
        # ELLE reasons every turn: known sources below their type's trust
        # are promoted, through KATIE, before ERIE reads the pool.
        self._promote_sources()
        stamp = self.tempe.stamp()
        # ERIE reads the pool BEFORE this turn is appended, so the
        # turn never retrieves itself.
        erie = self.erie.retrieve(pool=self._pool(register=register), query=user_text)
        record = self.katie.register_turn(
            stamp=stamp,
            channel_id=channel_id,
            role="user",
            content=user_text,
            author_id=author_id,
            author_name=author_name,
            trigger=trigger,
        )
        # KATIE's facts for each hit, read only when there are hits.
        wanted = {h.event_id for h in erie.hits}
        by_event = {e.event_id: e for e in self.katie.entries() if e.event_id in wanted} if wanted else {}
        hit_meta = {
            h.event_id: engine_block.HitMeta(
                # The hit at its latest standing, not its birth authority.
                kid_number=self.katie.kid_number(e.kid), subject=e.subject, authority=self.katie.standing(e)[1],
            )
            for h in erie.hits
            if (e := by_event.get(h.event_id)) is not None
        }
        return EngineContext(
            stamp=stamp,
            record=record,
            erie=erie,
            lessons=self.elle.lessons(),
            self_name=self_name,
            self_description=self_description,
            addressee_names=addressee_names,
            user_name=self._stated_user_name(),
            speaker_facts=self._speaker_facts(),
            kid_number=self.katie.kid_number(record.kid),
            hit_meta=hit_meta,
        )

    def _stated_user_name(self) -> str:
        """The name the user last stated for themselves, from the record.

        The Curator files the same statement as a folder (the person as
        an object with a KID); the speaker line reads the statement
        itself, so the name is known the turn it is said."""
        from .curator_cases import stated_name

        for e in reversed(self.katie.entries()):
            if e.subject == SUBJECT_TURN and e.role == "user":
                name = stated_name(e.content)
                if name:
                    return name
        return ""

    def _speaker_facts(self, cap: int = 8) -> tuple[tuple[str, int | None], ...]:
        """Facts the speaker stated about themselves, newest first.

        Read from the turns directly (the Curator files the same facts
        on the person's folder), so a fact is known the turn it is
        said, in every voice, whatever model answers."""
        from .curator_cases import self_facts_in

        out: list[tuple[str, int | None]] = []
        seen: set[str] = set()
        for e in reversed(self.katie.entries()):
            if e.subject != SUBJECT_TURN or e.role != "user":
                continue
            for statement, _objects in self_facts_in(e.content):
                key = " ".join(statement.lower().split())
                if key in seen:
                    continue
                seen.add(key)
                out.append((statement, self.katie.kid_number(e.kid)))
                if len(out) >= cap:
                    return tuple(out)
        return tuple(out)

    def record_reply(
        self,
        *,
        channel_id: int,
        reply: str,
        ctx: EngineContext,
        author_name: str = "",
        register: str = "",
    ) -> list[str]:
        """Record the bot's reply, then run ELLE over the pool.

        Returns lessons newly derived from this exchange.
        """
        stamp = self.tempe.stamp()
        self.katie.register_turn(
            stamp=stamp,
            channel_id=channel_id,
            role="assistant",
            content=reply,
            author_name=author_name,
            trigger="reply",
            # Which persona voice spoke, stamped on the record. The
            # history the model sees names the voice on the message
            # (name Frankenstein-<register>) and on ERIE hits, so one
            # voice does not echo another's turns as its own; the tag
            # never enters the reply text, and never as a KID or event id.
            register=register,
        )
        revoked = self.katie.revoked()
        pool = [
            {
                "role": t.role,
                "content": t.content,
                "author_name": t.author_name,
                "author_id": t.author_id,
                "day": t.day,
                "tick": t.tick,
                "event_id": t.event_id,
            }
            for t in self.katie.turns(channel_id)
            if t.event_id not in revoked
        ]
        new = self.elle.derive(history=pool, day=stamp.absolute_day, tick=stamp.tick)
        # ELLE reasons over every turn: a learned lesson that supersedes a
        # belief has KATIE revoke it, and the old lesson stops being one.
        # ELLE's own line first: a crash before KATIE's revoke leaves the old
        # turn live, so the next turn finds the same supersession again.
        for s in self.elle.supersessions(history=pool):
            self.elle.supersede(s.old_lesson, s.new_lesson, day=stamp.absolute_day, tick=stamp.tick)
            self.katie.revoke(stamp=self.tempe.stamp(), event_id=s.event_id, reason=s.reason)
        self.last_question_work = self.work_questions()
        return new

    def work_questions(self) -> dict:
        """ELLE's open questions: a folder for each held candidate, then one
        sectioned reasoning pass over the open pile (when a reasoner is set).

        Returns what ELLE did with her questions this turn, so the turn can
        report it: the folders opened and closed, how many open questions
        the reasoning pass covered, and the ones it changed (with their new
        state). An empty pile and no reasoner is an empty report, not an
        absence: ELLE ran her turn either way.
        """
        changed = elle_questions.open_questions(self.katie, self.tempe, self.elle.held())
        opened = [q for q in changed if q.closed is None]
        closed = [q for q in changed if q.closed is not None]
        reasoned = 0
        worked: list[dict] = []
        if self.elle_reasoner is not None:
            pile = elle_questions.open_pile(self.katie)
            done = elle_questions.reason(self.katie, self.tempe, self.elle_reasoner)
            if done is not None:
                self.last_reasoning = done.request
                reasoned = len(pile[: elle_questions.MAX_SECTIONS])
                by_number = {q.number: q for q in elle_questions.questions_in(self.katie)}
                worked = [
                    {"number": n, "question": by_number[n].question, "state": by_number[n].state}
                    for n in done.changed
                    if n in by_number
                ]
        return {
            "opened": [{"number": q.number, "question": q.question} for q in opened],
            "closed": [{"number": q.number, "question": q.question} for q in closed],
            "reasoned": reasoned,
            "changed": worked,
        }

    def _promote_sources(self) -> None:
        """ELLE's standing pass over the known sources; KATIE appends each promotion.

        Every source record is a book today (SOURCE_TYPE_DEFAULT). New ones
        enter at 8 already, so this pass moves only records ingested before
        trust-by-source-type. A second source type needs its type stored
        on the record before this pass may read it.
        """
        standings = self.katie.standings()
        sources = [
            {
                "event_id": e.event_id,
                "source_type": SOURCE_TYPE_DEFAULT,
                "state": standings.get(e.event_id, (e.state, e.authority))[0],
                "authority": standings.get(e.event_id, (e.state, e.authority))[1],
            }
            for e in self.katie.sources()
        ]
        for p in source_promotions(sources, SOURCE_TYPE_AUTHORITY):
            self.katie.regrade(
                stamp=self.tempe.stamp(), event_id=p.event_id, authority=p.authority,
                reason=p.reason, state=STATE_MATURE,
            )
