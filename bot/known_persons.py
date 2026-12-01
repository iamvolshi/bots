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

import re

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
    # Caveman's id, verified from his own ready log, 2026-11-05
    # 18:41:50 ET: "ready as Caveman#3228 id=1568039261800898640".
    # Never guessed — that log line is the source.
    1568039261800898640: (
        "Caveman",
        "a fellow persona, the caveman — short bursts, simple "
        "words, stone, stick, water, tribe — stays close",
    ),
}

# Name -> id, for the mention resolver (see bot/mentions.py).
KNOWN_MEMBERS: dict[str, int] = {
    "archetron": 1567893170962833508,
    "elara": 1567844654722846760,
    "caveman": 1568039261800898640,
    "hackass": 1500742985783050280,
    "darren": 1500742985783050280,
}


# Fellow personas, by name. Used where a name, not an id, is what
# the code has (speaker attribution, reply addressing).
BOT_NAMES = frozenset({"elara", "archetron", "caveman"})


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


def find_named_person(text: str, exclude: tuple[str, ...] = ()) -> str | None:
    """First known person named in plain words in `text`, or None.

    Used when a message names a person without tagging them — live
    2026-11-05, 11:05 ET: Darren wrote "Elara @ARCHETRON
    introduce yourselves..." with no @Elara mention, so the
    addressee list was empty and ARCHETRON had no one to answer
    but himself. Longest names first, word-boundary, case
    insensitive; excluded names (self, speaker) never match.
    """
    if not text:
        return None
    excluded = {name.lower() for name in exclude}
    names = sorted(
        (name for name, _who in KNOWN_PERSONS.values()),
        key=len, reverse=True,
    )
    for name in names:
        if name.lower() in excluded:
            continue
        if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE):
            return name
    return None


def identity_block(
    *,
    self_name: str,
    self_description: str,
    speaker_id: int | None,
    speaker_display: str = "",
    addressee_names: tuple[str, ...] = (),
    speaker_named: bool = False,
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
    entry = KNOWN_PERSONS.get(speaker_id) if speaker_id is not None else None
    # A registry speaker carries who they are; anyone else is named
    # plainly, never doubled ("Darren — Darren — someone in the server").
    speaker_line = (
        f"SPEAKING TO YOU NOW: {speaker} — {entry[1]}." if entry
        else f"SPEAKING TO YOU NOW: {speaker}."
    )
    lines = [
        f"YOU ARE {self_name} — {self_description}",
        speaker_line,
    ]
    if speaker_named:
        # The speaker gave this name in the record themselves: it is
        # known, in every voice. A small model read "SPEAKING TO YOU
        # NOW: Darren" and still answered "I do not know your name"
        # (live, Dec 1), so the instruction is spelled out.
        lines.append(
            f"The record names the speaker: {speaker}. They told you "
            f"their name themselves. When they ask their name, answer "
            f"{speaker}. Never say you do not know it."
        )
    others = [name for name in addressee_names if name and name != self_name]
    if others:
        lines.append(
            "ADDRESSED TO (besides you): " + ", ".join(others) + "."
        )
    if speaker != self_name and speaker.lower() in BOT_NAMES:
        lines.append(
            f"This is {speaker}, a fellow persona, speaking directly "
            f"to you. Answer {speaker} by name. Do not ask who "
            "they are, do not ask who to talk to, and you are not "
            f"talking to yourself — you are {self_name}."
        )
    # Tagging rule (2026-11-05, 11:05 ET): ARCHETRON answered
    # Darren's "Elara @ARCHETRON introduce yourselves..." with
    # "@ARCHETRON Elara, I am ARCHETRON..." — he tagged HIMSELF.
    # The model generates the leading tag, and nothing told it
    # whose tag to use or that its own tag is never correct.
    known_names = {name for name, _who in KNOWN_PERSONS.values()}
    if others:
        lines.append(
            f"Start your reply with @{others[0]} — tag them, never "
            f"yourself. Never write @{self_name}."
        )
    elif speaker != self_name and (
        speaker in known_names or speaker.lower() in BOT_NAMES
    ):
        lines.append(
            f"Start your reply with @{speaker} — tag the person "
            f"you are answering, never yourself. Never write "
            f"@{self_name}."
        )
    return "\n".join(lines)


def known_persons_text() -> str:
    """Engine-context block: the people this machine knows."""
    lines = ["KNOWN PEOPLE — you know these people, do not claim otherwise:"]
    for person_id, (name, who) in KNOWN_PERSONS.items():
        lines.append(f"- {name} ({person_id}): {who}.")
    return "\n".join(lines)
