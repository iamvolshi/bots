"""KATIE — the K-record, as a faithful Python PORT of the Rust engine.

Source of truth: ~/workspace/katie-repo/ (volshi-ai/KATIE, crate
katie 0.1.0), src/kid.rs + src/store.rs. The Rust kernel has no
FFI/CLI/HTTP surface, so this bot cannot call it — this file ports
the parts the bot needs, and labels every deviation. What is
faithfully ported (same bytes, same math):
- KID minting: birth_tick + born_at_unix + seq, three u64s packed
  big-endian and base64url-encoded — a 32-char kid_tag (kid.rs:33,
  store.rs kid_tag). kid_split decodes it back.
- Hash chain: SHA-256 over the entry's immutable core plus the
  previous entry's hash, fields joined with 0x1f, genesis "GENESIS"
  (store.rs hash_entry). k_end is excluded from the hash by design.
- Authority 0-9, trust = authority / 9 (the 0.0-1.0 grid).
- Fail closed: no KID, no read, no write. register/append refuse
  before birth; a tampered chain refuses to boot.

PORT deviations from the Rust store (deliberate, labelled):
- Storage is a JSONL file, not Postgres. One file per persona
  kernel, under the bot's data dir — no database on Darren's box.
- One GLOBAL hash chain per file, not one chain per (kid,
  subject) as in Rust. The file is per-kernel, so the chain is
  still per-kernel; per-subject chains would need one file per
  subject for the same guarantee.
- k_end is never closed in the JSONL file: entries are immutable
  lines, so an entry's interval stays open (k_end None). A newer
  entry for the same subject names the entry it supersedes in its
  `supersedes` field instead of mutating the old line. The record
  stays append-only — nothing here rewrites a line.
- TEK mapping: tek_t = wall-clock unix seconds, tek_e = 0,
  tek_k = k_start (the trifecta mirror's mapping, not the Rust
  kernel's tick/epoch/knowledge triple — the Rust kernel's TEK
  lives in kernel.rs and has no Python surface).
- pool = 0 in v1 (unused in this port; Rust carries a pool id).
- seq is random 63-bit at birth (Rust: process-local counter —
  the survey's own caveat is that two kernels born in the same
  tick and second collide). Stored, stable across restarts.
- Turn text is a 13th hash part, after prev_hash (Rust has no
  free-text content field). Without it, editing a turn's text
  would pass verification — the tamper test proves it does not.

Trust — the named socket: every entry carries `trust` on the
0.0-1.0 grid. v1 scores nothing: ordinary turns are recorded at
the ungraded midpoint (authority 5, trust 5/9 ≈ 0.56) and the
regrade path (append a regrade entry, never edit) exists for a
later scoring step. No trust value in v1 is a measurement.

What is stored: turns ARE stored with their text, in the local
data dir only (gitignored, never committed). v1 of the live bots
logged metadata only; that made resume impossible, and resume is
the point of this repo — a record you cannot read back is not a
memory. Nothing in the K-record is sent anywhere except to the
model as engine context for the persona's own replies.

Birth: one KID per persona kernel, minted once at first boot and
persisted in katie-state.json. A restart loads the same KID — the
kernel is reborn only if its state file is gone. That KID is the
RECORDER's identity. It is not stamped on entries.

Per-thing KIDs (Darren, 2026-11-20): every entry is a thing, and every
thing gets its own KID at birth. _append mints one (KID.mint at the
stamp's tick), registers it in kidmap.jsonl FIRST, then writes the
entry carrying that tag. The kidmap is the kernel's registry: line N
(from 1) is thing-KID number N, in birth order. The kernel's own KID
takes no number. On load, every entry's kid must be the next KID in
the kidmap; a kid the kidmap does not hold refuses the boot.

Legacy: records written before per-thing KIDs carry the kernel's own
tag on every line and have no kidmap. Those lines still load (they
cannot be re-tagged without breaking the chain), but only as a
prefix: once a per-thing line appears, the kernel's tag refuses.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .kid import GENESIS_HASH, KID, hash_entry, new_event_id
from .tempe import TempeStamp

# v1 trust socket: ungraded midpoint. Authority 5 of 9, trust 5/9.
DEFAULT_AUTHORITY = 5

# Entry states (Rust record.rs: WILD/CANDIDATE/GREYBOX/MATURE/REVOKED).
# A turn arrives WILD (unassessed); regrade moves it, by appending.
STATE_WILD = "WILD"
STATE_CANDIDATE = "CANDIDATE"
STATE_MATURE = "MATURE"
STATE_REVOKED = "REVOKED"
# States a regrade may move an entry to.
REGRADE_STATES = frozenset({STATE_CANDIDATE, STATE_MATURE, STATE_REVOKED})

# Subjects recorded in the K-record.
SUBJECT_TURN = "turn"
SUBJECT_SESSION = "session"
SUBJECT_REGRADE = "regrade"
# The thing-KID registry, beside the record: one line per KID, birth order.
KIDMAP_FILE = "kidmap.jsonl"
# Source texts ERIE retrieves alongside turns (seeds/frankenstein/).
# Persona biographies (scripts/ingest_biographies.py): one per register,
# subject "frankenstein-biography-<register>". ERIE serves a register only its
# own biography (EngineLoop._pool).
BIOGRAPHY_PREFIX = "frankenstein-biography-"
SOURCE_SUBJECT_PREFIXES = ("frankenstein-letter-", "frankenstein-chapter-", BIOGRAPHY_PREFIX)
# Trust is assigned at ingestion by the source type (Darren, Nov 21): a
# book or other known source is a known object, not a wild, and enters at
# 8, the machine's ceiling, as MATURE. A persona biography (a Wikipedia
# entry) is a known source too, also at 8: it must enter at its type's trust,
# because the promote pass reads every source as a book.
SOURCE_TYPE_AUTHORITY = {"book": 8, "biography": 8}
SOURCE_TYPE_DEFAULT = "book"
# Curator's folders (engines/curator.py): one per subject, subject
# "curator-folder-<subject>". A filing of the record, not a source: it is
# born WILD at the ungraded midpoint, like a turn.
FOLDER_PREFIX = "curator-folder-"
CURATOR_NAME = "Curator"
# ELLE's question folders (engines/elle_questions.py): one per open question,
# subject "elle-question-<n>". ELLE's workspace, not a filing of the record.
QUESTION_PREFIX = "elle-question-"
ELLE_NAME = "ELLE"


class KatieError(Exception):
    """KATIE refused: no KID, a tampered chain, or a bad record."""

@dataclass(frozen=True)
class KatieRecord:
    """One K-record entry, as stored (one JSONL line)."""

    event_id: str
    kid: str
    subject: str
    state: str
    authority: int
    trust: float
    k_start: int
    k_end: int | None
    tek_t: int
    tek_e: int
    tek_k: int
    evidence: list[str]
    reason: str
    prev_hash: str
    entry_hash: str
    day: int
    tick: int
    channel_id: int
    author_id: int | None = None
    author_name: str = ""
    # Which persona voice spoke: the register key in the cartridge (movie,
    # book, young-frankenstein). "" = unstamped (old lines, user turns,
    # sources). Metadata in the line only: NOT a hash input, so records
    # written before the stamp still verify.
    register: str = ""
    role: str = ""
    content: str = ""
    supersedes: str | None = None

    def to_line(self) -> str:
        return json.dumps(
            {
                "event_id": self.event_id,
                "kid": self.kid,
                "subject": self.subject,
                "state": self.state,
                "authority": self.authority,
                "trust": self.trust,
                "k_start": self.k_start,
                "k_end": self.k_end,
                "tek_t": self.tek_t,
                "tek_e": self.tek_e,
                "tek_k": self.tek_k,
                "evidence": self.evidence,
                "reason": self.reason,
                "prev_hash": self.prev_hash,
                "entry_hash": self.entry_hash,
                "day": self.day,
                "tick": self.tick,
                "channel_id": self.channel_id,
                "author_id": self.author_id,
                "author_name": self.author_name,
                "register": self.register,
                "role": self.role,
                "content": self.content,
                "supersedes": self.supersedes,
            },
            sort_keys=True,
            ensure_ascii=False,
        )

    @classmethod
    def from_line(cls, line: str) -> KatieRecord:
        data = json.loads(line)
        # Only the keys the line has: a field it lacks (an old line with no
        # register) takes its default instead of None.
        return cls(**{f: data[f] for f in cls.__dataclass_fields__ if f in data})


@dataclass
class KatieKernel:
    """One persona's KATIE kernel: born once, then append-only.

    data_dir holds katie-state.json (the KID + next k) and
    k-record.jsonl (the chain). Birth mints the KID; a restart
    loads it back — the kernel is not reborn.
    """

    data_dir: Path
    kid: KID | None = None
    _next_k: int = 0
    _prev_hash: str = GENESIS_HASH
    _entries: list[KatieRecord] = field(default_factory=list)
    # Thing-KID registry: index i holds the tag of KID number i + 1.
    _kidmap: list[str] = field(default_factory=list)
    _kid_numbers: dict[str, int] = field(default_factory=dict)
    # Standing now: thing event id -> (state, authority) of its latest regrade.
    _standing: dict[str, tuple[str, int]] = field(default_factory=dict)

    @property
    def state_path(self) -> Path:
        return self.data_dir / "katie-state.json"

    @property
    def record_path(self) -> Path:
        return self.data_dir / "k-record.jsonl"

    @property
    def kidmap_path(self) -> Path:
        return self.data_dir / KIDMAP_FILE

    @property
    def born(self) -> bool:
        return self.kid is not None

    def boot(self, birth_tick: int) -> KID:
        """Load the kernel (same KID as last run) or birth it.

        Also loads the chain and verifies it. A hash failure is a
        hard refusal — a tampered record is never silently
        extended. A torn last line (crash mid-append, unparseable
        JSON) is dropped with the loss logged by the caller: that
        is a torn write, not tampering.
        """
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.state_path.is_file():
            saved = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.kid = KID(
                birth_tick=int(saved["birth_tick"]),
                born_at_unix=int(saved["born_at_unix"]),
                seq=int(saved["seq"]),
            )
            self._next_k = int(saved.get("next_k", 0))
        else:
            self.kid = KID.mint(birth_tick=birth_tick)
            self._next_k = 0
            self._save_state()
        self._load_kidmap()
        self._load_chain()
        return self.kid

    def _save_state(self) -> None:
        assert self.kid is not None
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "birth_tick": self.kid.birth_tick,
                    "born_at_unix": self.kid.born_at_unix,
                    "seq": self.kid.seq,
                    "kid_tag": self.kid.tag,
                    "next_k": self._next_k,
                },
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.state_path)

    def _load_kidmap(self) -> None:
        """Read the thing-KID registry. A torn last line is dropped."""
        self._kidmap = []
        self._kid_numbers = {}
        if not self.kidmap_path.is_file():
            return
        raw = self.kidmap_path.read_text(encoding="utf-8")
        lines = raw.splitlines()
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                number, tag = int(row["number"]), str(row["tag"])
            except (ValueError, KeyError, TypeError):
                if index == len(lines) - 1:
                    continue  # torn tail: crash mid-mint
                raise KatieError(f"kidmap line {index}: unreadable")
            if number != len(self._kidmap) + 1 or tag in self._kid_numbers:
                raise KatieError(
                    f"kidmap line {index}: KID {number} out of birth order"
                )
            self._kidmap.append(tag)
            self._kid_numbers[tag] = number
        if raw and (len(self._kidmap) != len([l for l in lines if l.strip()])
                    or not raw.endswith("\n")):
            # A torn tail (crash mid-mint) was dropped: rewrite the file
            # from the parsed lines, so the next mint does not append
            # onto the torn bytes.
            self._write_kidmap()

    def _write_kidmap(self) -> None:
        """Rewrite the kidmap file from memory (repair only, never a renumber)."""
        tmp = self.kidmap_path.with_suffix(".tmp")
        tmp.write_text(
            "".join(self._kidmap_line(i + 1, t) for i, t in enumerate(self._kidmap)),
            encoding="utf-8",
        )
        tmp.replace(self.kidmap_path)

    def _check_kid(self, index: int, record: KatieRecord, things: int) -> int:
        """The entry's kid must be the next thing-KID (or a legacy line).

        Returns how many thing-KIDs the record has used so far.
        """
        if things < len(self._kidmap) and record.kid == self._kidmap[things]:
            return things + 1
        if record.kid == self.kid.tag and things == 0:
            return 0  # legacy: written before per-thing KIDs
        if record.kid in self._kid_numbers:
            raise KatieError(
                f"k-record line {index}: KID "
                f"{self._kid_numbers[record.kid]} out of birth order"
            )
        raise KatieError(
            f"k-record line {index}: kid mismatch "
            f"(not a KID this kernel minted)"
        )

    def _load_chain(self) -> None:
        """Read the chain back; verify hashes + k contiguity.

        Returns the number of torn lines dropped (0 normally).
        Raises KatieError on a hash or contiguity failure.
        """
        self._entries = []
        self._standing = {}
        self._prev_hash = GENESIS_HASH
        if not self.record_path.is_file():
            return
        raw_lines = self.record_path.read_text(encoding="utf-8").splitlines()
        torn = 0
        lines: list[str] = []
        for line in raw_lines:
            if not line.strip():
                continue
            try:
                json.loads(line)
            except ValueError:
                torn += 1  # torn tail: crash mid-append, not tampering
                continue
            lines.append(line)
        things = 0
        for index, line in enumerate(lines):
            record = KatieRecord.from_line(line)
            things = self._check_kid(index, record, things)
            if record.k_start != index:
                raise KatieError(
                    f"k-record line {index}: k_start {record.k_start} "
                    f"breaks contiguity (expected {index})"
                )
            if record.prev_hash != self._prev_hash:
                raise KatieError(
                    f"k-record line {index}: prev_hash break — "
                    f"chain tampered or torn"
                )
            recomputed = hash_entry(
                kid=record.kid,
                subject=record.subject,
                state=record.state,
                authority=record.authority,
                pool=0,
                k_start=record.k_start,
                tek_t=record.tek_t,
                tek_e=record.tek_e,
                tek_k=record.tek_k,
                evidence_json=json.dumps(
                    record.evidence, ensure_ascii=False, separators=(",", ":")
                ),
                reason=record.reason,
                prev_hash=record.prev_hash,
                content=record.content,
            )
            if recomputed != record.entry_hash:
                raise KatieError(
                    f"k-record line {index}: entry_hash mismatch — "
                    f"chain tampered"
                )
            self._entries.append(record)
            self._note_standing(record)
            self._prev_hash = record.entry_hash
        self._next_k = len(self._entries)
        if things < len(self._kidmap):
            # Minted, but the entry never landed (crash between the
            # kidmap write and the record write): that thing was never
            # born. Drop the dangling registrations.
            self._kidmap = self._kidmap[:things]
            self._kid_numbers = {t: i + 1 for i, t in enumerate(self._kidmap)}
            self._write_kidmap()
        if torn:
            # Rewrite is NOT allowed for entries — but a torn tail
            # was never a complete entry. Drop it by truncating
            # the file to the verified lines, and say so.
            self.record_path.write_text(
                "".join(line + "\n" for line in lines), encoding="utf-8"
            )
        self._torn_dropped = torn

    @property
    def torn_dropped(self) -> int:
        return getattr(self, "_torn_dropped", 0)

    def verify_chain(self) -> tuple[bool, str]:
        """Re-verify the in-memory chain: hashes, links, contiguity."""
        prev = GENESIS_HASH
        for index, record in enumerate(self._entries):
            if record.k_start != index or record.prev_hash != prev:
                return False, f"line {index}: link break"
            recomputed = hash_entry(
                kid=record.kid,
                subject=record.subject,
                state=record.state,
                authority=record.authority,
                pool=0,
                k_start=record.k_start,
                tek_t=record.tek_t,
                tek_e=record.tek_e,
                tek_k=record.tek_k,
                evidence_json=json.dumps(
                    record.evidence, ensure_ascii=False, separators=(",", ":")
                ),
                reason=record.reason,
                prev_hash=record.prev_hash,
                content=record.content,
            )
            if recomputed != record.entry_hash:
                return False, f"line {index}: hash mismatch"
            prev = record.entry_hash
        return True, f"{len(self._entries)} entries, chain intact"

    def _append(
        self,
        *,
        stamp: TempeStamp,
        subject: str,
        state: str,
        reason: str,
        channel_id: int,
        role: str = "",
        content: str = "",
        author_id: int | None = None,
        author_name: str = "",
        authority: int = DEFAULT_AUTHORITY,
        evidence: list[str] | None = None,
        supersedes: str | None = None,
        register: str = "",
    ) -> KatieRecord:
        if self.kid is None:
            raise KatieError("KATIE refused: no KID — kernel not born")
        evidence = list(evidence or [])
        k_start = self._next_k
        tek_t = int(time.time())
        thing_kid = self._mint_thing_kid(stamp.tick)
        entry_hash = hash_entry(
            kid=thing_kid,
            subject=subject,
            state=state,
            authority=authority,
            pool=0,
            k_start=k_start,
            tek_t=tek_t,
            tek_e=0,
            tek_k=k_start,
            evidence_json=json.dumps(
                evidence, ensure_ascii=False, separators=(",", ":")
            ),
            reason=reason,
            prev_hash=self._prev_hash,
            content=content,
        )
        record = KatieRecord(
            event_id=new_event_id(),
            kid=thing_kid,
            subject=subject,
            state=state,
            authority=authority,
            trust=authority / 9,
            k_start=k_start,
            k_end=None,
            tek_t=tek_t,
            tek_e=0,
            tek_k=k_start,
            evidence=evidence,
            reason=reason,
            prev_hash=self._prev_hash,
            entry_hash=entry_hash,
            day=stamp.absolute_day,
            tick=stamp.tick,
            channel_id=channel_id,
            author_id=author_id,
            author_name=author_name,
            register=register,
            role=role,
            content=content,
            supersedes=supersedes,
        )
        try:
            with self.record_path.open("a", encoding="utf-8") as fh:
                fh.write(record.to_line() + "\n")
        except OSError:
            # The entry was not born: its KID goes back unused, so the
            # next thing takes this number and the load order holds.
            self._kidmap.pop()
            del self._kid_numbers[thing_kid]
            self._write_kidmap()
            raise
        self._entries.append(record)
        self._note_standing(record)
        self._prev_hash = entry_hash
        self._next_k += 1
        self._save_state()
        return record

    @staticmethod
    def _kidmap_line(number: int, tag: str) -> str:
        return json.dumps({"number": number, "tag": tag}, sort_keys=True) + "\n"

    def _mint_thing_kid(self, birth_tick: int) -> str:
        """Mint a KID for the thing being born; register it first."""
        while True:
            tag = KID.mint(birth_tick=birth_tick).tag
            if tag not in self._kid_numbers and tag != self.kid.tag:
                break
        number = len(self._kidmap) + 1
        with self.kidmap_path.open("a", encoding="utf-8") as fh:
            fh.write(self._kidmap_line(number, tag))
        self._kidmap.append(tag)
        self._kid_numbers[tag] = number
        return tag

    def kid_number(self, tag: str) -> int | None:
        """A thing-KID's number (from 1), or None (legacy / unknown)."""
        return self._kid_numbers.get(tag)

    def kidmap(self) -> dict[int, str]:
        """Every thing-KID this kernel minted: number -> tag."""
        return {i + 1: tag for i, tag in enumerate(self._kidmap)}

    def register_turn(
        self,
        *,
        stamp: TempeStamp,
        channel_id: int,
        role: str,
        content: str,
        author_id: int | None = None,
        author_name: str = "",
        trigger: str = "reply",
        register: str = "",
    ) -> KatieRecord:
        """Register one conversation turn at birth. Fail closed.

        `register` stamps which persona voice spoke (assistant turns only).
        """
        prior = self.last_turn(channel_id)
        return self._append(
            stamp=stamp,
            subject=SUBJECT_TURN,
            state=STATE_WILD,
            reason=f"{role} turn ({trigger})",
            channel_id=channel_id,
            role=role,
            content=content,
            author_id=author_id,
            author_name=author_name,
            evidence=[author_name] if author_name else [],
            supersedes=prior.event_id if prior is not None else None,
            register=register,
        )

    def register_source(
        self,
        *,
        stamp: TempeStamp,
        subject: str,
        content: str,
        author_name: str,
        reason: str,
        evidence: list[str],
        channel_id: int = 0,
        source_type: str = SOURCE_TYPE_DEFAULT,
    ) -> KatieRecord:
        """Register one source text (e.g. a novel chapter), minted now.

        Same append path as a turn: hash-chained, never backdated. The
        source type sets the trust at ingestion: a book enters MATURE at 8.
        """
        if source_type not in SOURCE_TYPE_AUTHORITY:
            raise KatieError(f"unknown source type {source_type!r}")
        return self._append(
            stamp=stamp,
            subject=subject,
            state=STATE_MATURE,
            reason=reason,
            channel_id=channel_id,
            role="",
            content=content,
            author_name=author_name,
            authority=SOURCE_TYPE_AUTHORITY[source_type],
            evidence=list(evidence),
        )

    def register_folder(
        self,
        *,
        stamp: TempeStamp,
        subject: str,
        content: str,
        reason: str,
        channel_id: int = 0,
        supersedes: str | None = None,
    ) -> KatieRecord:
        """Register one Curator folder for `subject`: its own KID at birth.

        A change is a new folder whose `supersedes` names the one it
        replaces; the old folder is never edited.
        """
        return self._append(
            stamp=stamp,
            subject=f"{FOLDER_PREFIX}{subject}",
            state=STATE_WILD,
            reason=reason,
            channel_id=channel_id,
            content=content,
            author_name=CURATOR_NAME,
            authority=DEFAULT_AUTHORITY,
            evidence=[subject],
            supersedes=supersedes,
        )

    def register_question(
        self,
        *,
        stamp: TempeStamp,
        number: int,
        content: str,
        reason: str,
        evidence: list[str],
        supersedes: str | None = None,
    ) -> KatieRecord:
        """Register one ELLE question folder: its own KID at birth.

        A change is a new folder whose `supersedes` names the one it
        replaces; the old folder is never edited.
        """
        return self._append(
            stamp=stamp,
            subject=f"{QUESTION_PREFIX}{number}",
            state=STATE_WILD,
            reason=reason,
            channel_id=0,
            content=content,
            author_name=ELLE_NAME,
            authority=DEFAULT_AUTHORITY,
            evidence=list(evidence),
            supersedes=supersedes,
        )

    def register_session(
        self, *, stamp: TempeStamp, reason: str, channel_id: int = 0
    ) -> KatieRecord:
        """Append a boot / exit session record (exit-append)."""
        return self._append(
            stamp=stamp,
            subject=SUBJECT_SESSION,
            state=STATE_WILD,
            reason=reason,
            channel_id=channel_id,
            evidence=[],
        )

    def regrade(
        self, *, stamp: TempeStamp, event_id: str, authority: int,
        reason: str, state: str = STATE_CANDIDATE,
    ) -> KatieRecord:
        """Regrade by appending — never by editing the old entry.

        The regrade always supersedes the thing itself (never another
        regrade), so a thing's standing is its latest regrade (standing).
        """
        if not 0 <= authority <= 9:
            raise KatieError(f"authority must be 0-9, got {authority}")
        if state not in REGRADE_STATES:
            raise KatieError(f"regrade refused: state {state!r}")
        target = next(
            (e for e in self._entries if e.event_id == event_id), None
        )
        if target is None:
            raise KatieError(f"regrade refused: unknown event {event_id}")
        if target.subject == SUBJECT_REGRADE:
            raise KatieError("regrade refused: regrade the thing, not a regrade")
        # A revocation stands: the machine never un-revokes or re-revokes.
        if self._standing.get(event_id, ("", 0))[0] == STATE_REVOKED:
            raise KatieError("regrade refused: the entry is revoked")
        return self._append(
            stamp=stamp,
            subject=SUBJECT_REGRADE,
            state=state,
            reason=reason,
            channel_id=target.channel_id,
            authority=authority,
            evidence=[event_id],
            supersedes=event_id,
        )

    def revoke(self, *, stamp: TempeStamp, event_id: str, reason: str) -> KatieRecord:
        """Revoke a belief: state REVOKED, trust 0, by appending.

        The state is what makes it a revocation (Darren, Nov 21): a 0 alone
        is not one. The old entry stays in the record, visible in audit.
        """
        return self.regrade(
            stamp=stamp, event_id=event_id, authority=0, reason=reason,
            state=STATE_REVOKED,
        )

    def _note_standing(self, record: KatieRecord) -> None:
        # Only a regrade moves standing. A turn's own `supersedes` names
        # the prior turn in its channel and is not a regrade.
        if record.subject == SUBJECT_REGRADE and record.supersedes is not None:
            self._standing[record.supersedes] = (record.state, record.authority)

    def standing(self, record: KatieRecord) -> tuple[str, int]:
        """(state, authority) now: the latest regrade of the thing, else its birth."""
        return self._standing.get(record.event_id, (record.state, record.authority))

    def standings(self) -> dict[str, tuple[str, int]]:
        """event id -> (state, authority) for every regraded thing."""
        return dict(self._standing)

    def revoked(self) -> set[str]:
        """Event ids whose standing now is REVOKED."""
        return {eid for eid, (state, _a) in self._standing.items() if state == STATE_REVOKED}

    # -- reads (resume + retrieval pool) ----------------------------

    def entries(self) -> list[KatieRecord]:
        return list(self._entries)

    def turns(self, channel_id: int | None = None) -> list[KatieRecord]:
        turns = [e for e in self._entries if e.subject == SUBJECT_TURN]
        if channel_id is not None:
            turns = [e for e in turns if e.channel_id == channel_id]
        return turns

    def last_turn(self, channel_id: int) -> KatieRecord | None:
        channel_turns = self.turns(channel_id)
        return channel_turns[-1] if channel_turns else None

    def sessions(self) -> list[KatieRecord]:
        return [e for e in self._entries if e.subject == SUBJECT_SESSION]

    def sources(self) -> list[KatieRecord]:
        """Source texts (the novel's letters and chapters), record order."""
        return [
            e for e in self._entries
            if e.subject.startswith(SOURCE_SUBJECT_PREFIXES)
        ]
