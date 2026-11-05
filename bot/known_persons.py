"""Known persons — the people (and bots) this machine lives with.

Seeded from verified live ids (2026-11-05): the bots' own app ids
from their ready logs, Darren's id from the @Elara messages. A bot
must never say "I don't know her yet" about the other bot — the
other bot is in this registry from the first boot, and the engine
context carries it into every model call.

Add a person here only when their id is verified from a live log,
never from a guess. This registry is also the fallback the mention
resolver uses when the guild member cache is empty (see mentions.py).
"""
from __future__ import annotations

# id -> (display name, who they are, to this machine)
KNOWN_PERSONS: dict[int, tuple[str, str]] = {
    1567893170962833508: (
        "ARCHETRON",
        "the assembled machine itself — the other bot, not a stranger",
    ),
    1567844654722846760: (
        "Elara",
        "the singer, with GRooVeMaKeRs — the other bot, not a stranger",
    ),
    1500742985783050280: (
        "Darren",
        "Darren Hall, Nirmata — the maker, the one who built this machine",
    ),
}

# Name -> id, for the mention resolver (see bot/mentions.py).
KNOWN_MEMBERS: dict[str, int] = {
    "archetron": 1567893170962833508,
    "elara": 1567844654722846760,
    "hackass": 1500742985783050280,
    "darren": 1500742985783050280,
}


def describe(person_id: int | None) -> str | None:
    """One line about a known person id, or None if unknown."""
    if person_id is None:
        return None
    entry = KNOWN_PERSONS.get(person_id)
    if entry is None:
        return None
    name, who = entry
    return f"{name} ({person_id}): {who}"


def known_persons_text() -> str:
    """Engine-context block: the people this machine knows."""
    lines = ["KNOWN PEOPLE — you know these people, do not claim otherwise:"]
    for person_id, (name, who) in KNOWN_PERSONS.items():
        lines.append(f"- {name} ({person_id}): {who}.")
    return "\n".join(lines)
