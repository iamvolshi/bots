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

Honest status (2026-11-05):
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
  The CognitiveProvider judgment step is a socket, not wired.
- The model call itself is still a model (Meta Spark Contributor).
  The engines direct, stamp, register, retrieve and record around
  it — they are not the model, and the model is not them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .elle import ElleEngine
from .erie import ErieResult, ErieRetriever
from .katie import (
    SOURCE_SUBJECT_PREFIXES, SUBJECT_TURN, KatieError, KatieKernel, KatieRecord,
)
from .tempe import TempeSocket, TempeStamp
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

    def to_text(self) -> str:
        """Plain-language engine block, sent as a system message."""
        lines = [
            "ENGINE CONTEXT — this is the machine talking about itself, "
            "not a persona line:",
        ]
        if self.self_name:
            lines.append(
                identity_block(
                    self_name=self.self_name,
                    self_description=self.self_description,
                    speaker_id=self.record.author_id,
                    speaker_display=self.record.author_name,
                    addressee_names=self.addressee_names,
                )
            )
        lines.append(
            f"TEMPE: today is absolute day {self.stamp.absolute_day} "
            f"(year {self.stamp.year}, day {self.stamp.day_index + 1} of "
            f"{self.stamp.year_length}"
            + (" — the remainder day, day 365" if self.stamp.is_remainder_day else "")
            + f"). Tick {self.stamp.tick}. The day is the only constant.",
        )
        # Darren's rule (2026-11-11): no bot prints a full KID or
        # event id in chat. The model parrots this block —
        # ARCHETRON echoed the full KID and event id verbatim in
        # #volvabard at 19:58 ET — so the block itself carries
        # only the first 6 characters of each. The model cannot
        # echo what it never sees; the full ids stay in the
        # record and the log, never in the prompt.
        lines.append(
            "KATIE: this message is registered as event "
            f"{self.record.event_id[:6]}..., KID {self.record.kid[:6]}..., "
            f"trust {self.record.trust:.2f} (ungraded midpoint in v1). "
            "The record is append-only; nothing here rewrites it."
        )
        lines.append(known_persons_text())
        if self.erie.found:
            lines.append(
                "ERIE: from the durable K-record, with provenance: "
                + "; ".join(
                    f"[day {h.day}, tick {h.tick}] {h.text[:120]}"
                    for h in self.erie.hits
                )
            )
        else:
            lines.append(
                "ERIE: no record of this in the K-record. "
                "Say so if asked — do not invent one."
            )
        if self.lessons:
            lines.append(
                "ELLE (derived lessons, not record): "
                + "; ".join(self.lessons)
            )
        else:
            lines.append("ELLE: no derived lessons yet.")
        return "\n".join(lines)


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
        """Last turns in a channel, as short-term history seeds."""
        turns = self.katie.turns(channel_id)[-limit:]
        return [
            {
                "role": t.role,
                "content": t.content,
                "speaker": t.author_name,
                "day": t.day,
                "tick": t.tick,
            }
            for t in turns
            if t.role in ("user", "assistant") and t.content
        ]

    # -- per-message loop --------------------------------------------

    def _pool(self, channel_id: int | None = None) -> list[dict]:
        """ERIE's pool: turns plus source texts (the novel), record order.

        Source records ride every channel's pool. Turn history
        (katie.turns) stays turns only.
        """
        records = [
            e for e in self.katie.entries()
            if e.subject.startswith(SOURCE_SUBJECT_PREFIXES)
            or (
                e.subject == SUBJECT_TURN
                and (channel_id is None or e.channel_id == channel_id)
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
    ) -> EngineContext:
        """Run one message through the engines, in order."""
        stamp = self.tempe.stamp()
        # ERIE reads the pool BEFORE this turn is appended, so the
        # turn never retrieves itself.
        erie = self.erie.retrieve(pool=self._pool(), query=user_text)
        record = self.katie.register_turn(
            stamp=stamp,
            channel_id=channel_id,
            role="user",
            content=user_text,
            author_id=author_id,
            author_name=author_name,
            trigger=trigger,
        )
        return EngineContext(
            stamp=stamp,
            record=record,
            erie=erie,
            lessons=self.elle.lessons(),
            self_name=self_name,
            self_description=self_description,
            addressee_names=addressee_names,
        )

    def record_reply(
        self,
        *,
        channel_id: int,
        reply: str,
        ctx: EngineContext,
        author_name: str = "",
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
        )
        pool = [
            {
                "role": t.role,
                "content": t.content,
                "author_name": t.author_name,
                "author_id": t.author_id,
                "day": t.day,
                "tick": t.tick,
            }
            for t in self.katie.turns(channel_id)
        ]
        return self.elle.derive(history=pool, day=stamp.absolute_day, tick=stamp.tick)
