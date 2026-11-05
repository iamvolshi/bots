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
        "the assembled machine itself — ARCHE directing "
        "TEMPE -> KATIE -> ERIE -> ELLE, the whole machine talking",
    ),
    1567844654722846760: (
        "Elara",
        "a fellow persona, the singer with GRooVeMaKeRs — "
        "Darren's first ArchePersona, not a stranger",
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


def speaker_name(person_id: int | None, display_name: str = "") -> str:
    """Who is speaking, by name — known registry first, then the
    Discord display name. Never a guess: an unknown id stays the
    display name (or "Someone"), never a known person's name."""
    if person_id is not None and person_id in KNOWN_PERSONS:
        return KNOWN_PERSONS[person_id][0]
    return (display_name or "").strip() or "Someone"


def who_is(person_id: int | None, display_name: str = "") -> str:
    """One line about who the speaker is, for the model context."""
    entry = KNOWN_PERSONS.get(person_id) if person_id is not None else None
    if entry is not None:
        return f"{entry[0]} — {entry[1]}"
    name = (display_name or "").strip()
    return f"{name} — someone in the server" if name else "Someone in the server"


def identity_block(
    *,
    self_name: str,
    self_description: str,
    speaker_id: int | None,
    speaker_display: str = "",
    addressee_names: tuple[str, ...] = (),
) -> str:
    """Who the bot is, who is speaking to it, and who was addressed.

    This is the block the live bot-to-bot mess (2026-11-05,
    #volvabard) was missing: ARCHETRON was handed Elara's words
    with no speaker attached, so he asked "start chatting with
    who?", and Elara was handed Darren's words addressed to
    ARCHETRON and thought she was being asked to talk to herself.
    A message must never reach the model without a speaker.
    """
    speaker = speaker_name(speaker_id, speaker_display)
    lines = [
        f"YOU ARE {self_name} — {self_description}",
        f"SPEAKING TO YOU NOW: {speaker} — {who_is(speaker_id, speaker_display)}.",
    ]
    others = [name for name in addressee_names if name and name != self_name]
    if others:
        lines.append(
            "ADDRESSED TO (besides you): " + ", ".join(others) + "."
        )
    if (
        speaker_id is not None
        and speaker_id in KNOWN_PERSONS
        and speaker != self_name
        and speaker in ("Elara", "ARCHETRON")
    ):
        lines.append(
            f"This is {speaker}, a fellow persona, speaking directly "
            f"to you. Answer {speaker} by name. Do not ask who "
            "they are, do not ask who to talk to, and you are not "
            f"talking to yourself — you are {self_name}."
        )
    return "\n".join(lines)


def known_persons_text() -> str:
    """Engine-context block: the people this machine knows."""
    lines = ["KNOWN PEOPLE — you know these people, do not claim otherwise:"]
    for person_id, (name, who) in KNOWN_PERSONS.items():
        lines.append(f"- {name} ({person_id}): {who}.")
    return "\n".join(lines)
