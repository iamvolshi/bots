"""KID + hash chain primitives — faithful Python port of Rust katie.

Source: ~/workspace/katie-repo/ src/kid.rs + src/store.rs (kid_tag,
hash_entry). These are pure functions with no I/O, so they live in
their own module: the store (katie.py) imports them, tests import
them directly.

PORT deviations (also noted in katie.py):
- seq is random 63-bit at birth (Rust: process-local counter —
  two kernels born in the same tick and second would collide).
- Turn text is a 13th hash part, after prev_hash (Rust has no
  free-text content field). Without it, editing a turn's text
  would pass verification.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass

GENESIS_HASH = "GENESIS"

def new_event_id() -> str:
    """UUIDv7: 48-bit millisecond timestamp, version 7, variant 10."""
    import secrets
    import uuid

    ms = int(time.time() * 1000) & 0xFFFFFFFFFFFF
    rand = secrets.randbits(62)
    value = (
        (ms << 80)
        | (0x7 << 76)
        | ((rand >> 50) & 0xFFF) << 64
        | (0x2 << 62)
        | (rand & 0x3FFFFFFFFFFFFFFF)
    )
    return str(uuid.UUID(int=value))


def kid_tag(birth_tick: int, born_at_unix: int, seq: int) -> str:
    """KID registry key: 3 x u64 big-endian, base64url — 32 chars.

    Faithful port of store.rs kid_tag. 24 bytes encode to exactly
    32 base64url chars, no padding.
    """
    raw = (
        int(birth_tick).to_bytes(8, "big")
        + int(born_at_unix).to_bytes(8, "big")
        + int(seq).to_bytes(8, "big")
    )
    return base64.urlsafe_b64encode(raw).decode("ascii")


def kid_split(tag: str) -> tuple[int, int, int] | None:
    """Decode a kid_tag back to (birth_tick, born_at_unix, seq)."""
    try:
        raw = base64.urlsafe_b64decode(tag.encode("ascii"))
    except Exception:
        return None
    if len(raw) != 24:
        return None
    return (
        int.from_bytes(raw[0:8], "big"),
        int.from_bytes(raw[8:16], "big"),
        int.from_bytes(raw[16:24], "big"),
    )


def hash_entry(
    *,
    kid: str,
    subject: str,
    state: str,
    authority: int,
    pool: int,
    k_start: int,
    tek_t: int,
    tek_e: int,
    tek_k: int,
    evidence_json: str,
    reason: str,
    prev_hash: str,
    content: str = "",
) -> str:
    """SHA-256 over the immutable core + prev hash, 0x1f-joined.

    Faithful port of store.rs hash_entry: same field order, same
    separator, same hex digest. k_end is excluded by design.
    PORT addition: `content` is a 13th hash part, after prev_hash.
    Rust has no free-text content field — its evidence array IS the
    content — but this port stores turn text in `content`, and
    leaving it outside the hash would let an edit to a turn's text
    pass verification. The 12 Rust parts keep their order.
    """
    parts = [
        kid, subject, state, str(authority), str(pool), str(k_start),
        str(tek_t), str(tek_e), str(tek_k), evidence_json, reason,
        prev_hash, content,
    ]
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()


@dataclass(frozen=True)
class KID:
    """A kernel's birth registration (kid.rs)."""

    birth_tick: int
    born_at_unix: int
    seq: int

    @property
    def tag(self) -> str:
        return kid_tag(self.birth_tick, self.born_at_unix, self.seq)

    @classmethod
    def mint(cls, birth_tick: int, seq: int | None = None) -> KID:
        """Mint a birth registration.

        PORT deviation: seq defaults to a random 63-bit value, not
        0. Rust's seq is a process-local counter, and the survey
        found the consequence: two kernels born in the same tick
        and second mint the SAME kid_tag. Two personas on one box
        must never share a KID, so birth randomises the
        disambiguator and stores it in katie-state.json — stable
        across restarts, unique across kernels.
        """
        import secrets

        return cls(
            birth_tick=birth_tick,
            born_at_unix=int(time.time()),
            seq=seq if seq is not None else secrets.randbits(63),
        )


