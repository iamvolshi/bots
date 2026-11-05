"""Turn literal "@Name" text from the model into real Discord mentions.

Discord does NOT parse "@Username" in a message's text into a
mention — only the "<@user_id>" form renders as a blue mention
pill and actually notifies. The model writes "@ARCHETRON" /
"@Elara" as plain words, so a bot talking about another bot just
prints the name in white (seen live 2026-11-05, #volvabard:
Elara's "@ARCHETRON / You were looking for me" printed, it did
not stick).

Fix: before sending a model reply, replace "@Name" with "<@id>"
for names that match a real member of the guild. Unknown names
are left untouched — never invent an ID — and @everyone / @here
are never resolved.

Second failure (2026-11-05, 09:23, #volvabard): the first fix
worked in tests but not live — Elara on the fixed HEAD still
printed "@Archetron" plain. Cause: she runs WITHOUT the
privileged Members intent (intents.members off by default), so
guild.members / channel.members hold only herself; the resolver's
only other sources were the message author (Darren) and its
mentions (herself). ARCHETRON was never in the map. So this
module now also carries KNOWN_MEMBERS — the real VOLSHi ids for
the people the bots actually talk to — merged in first, so a
tag resolves even with an empty member cache and no intent.
Guild members still win on a name collision (live data first).
"""
from __future__ import annotations

import re

import discord

from .known_persons import KNOWN_MEMBERS

# Sends allow user mentions only. No @everyone, no @here, no roles.
MENTIONS = discord.AllowedMentions(
    users=True, everyone=False, roles=False, replied_user=False
)

_SKIP_NAMES = {"everyone", "here"}

# Real VOLSHi user ids, verified from live bot logs 2026-11-05:
# Elara app 1567844654722846760 (ready log), ARCHETRON app
# 1567893170962833508 (replied-to log), Darren 1500742985783050280
# (author of the @Elara messages). Static on purpose: the bots
# run without Members intent, so the guild member cache cannot be
# trusted to contain even the other bot. Add a name here only
# when its id is verified from a live log, never from a guess.
# The map lives in bot/known_persons.py (the same registry the
# engine context uses so a bot never says it does not know the
# other bot); it is re-exported here so existing imports keep
# working.


def member_map(members) -> dict[str, int]:
    """Build a lowercased name -> user id map from member objects.

    Each member contributes its display name and its username.
    First name seen wins on a collision.
    """
    mapping: dict[str, int] = {}
    for member in members or []:
        user_id = getattr(member, "id", None)
        if user_id is None:
            continue
        for name in (
            getattr(member, "display_name", None),
            getattr(member, "name", None),
        ):
            if name:
                mapping.setdefault(str(name).lower(), user_id)
    return mapping


def _merged_map(members) -> dict[str, int]:
    """Name -> id map: KNOWN_MEMBERS first, guild members over it.

    `members` may be a name -> id dict, an iterable of member
    objects, or None / empty — the known map alone still resolves
    "@ARCHETRON" with no member cache at all.
    """
    merged: dict[str, int] = dict(KNOWN_MEMBERS)
    if members is None:
        return merged
    if isinstance(members, dict):
        merged.update(members)
    else:
        merged.update(member_map(members))
    return merged


def resolve_mentions_with_report(
    text: str, members
) -> tuple[str, list[str], list[str]]:
    """Resolve literal "@Name" to "<@id>", reporting what happened.

    Returns (resolved_text, resolved_names, unresolved_names):
    names (lowercased, without the @) that were turned into real
    mentions, and @names found in the text that stayed plain
    because no id is known for them. @everyone / @here are never
    resolved and are not reported as unresolved either.
    """
    if not text or "@" not in text:
        return text, [], []
    mapping = _merged_map(members)
    # Longest names first: "ARCHETRON" must win over a shorter
    # name that is a prefix of it.
    names = sorted(
        (name for name in mapping if name not in _SKIP_NAMES),
        key=len,
        reverse=True,
    )
    resolved = text
    resolved_names: list[str] = []
    for name in names:
        pattern = re.compile(
            r"(?<!\w)@" + re.escape(name) + r"(?!\w)", re.IGNORECASE
        )
        resolved, count = pattern.subn(f"<@{mapping[name]}>", resolved)
        if count:
            resolved_names.append(name)
    # Unresolved scan — bug fix (2026-11-05, live #volvabard): the
    # old code scanned the ORIGINAL text, so the digits inside an
    # already-formed "<@1567893170962833508>" matched as an
    # unresolved "@1567893170962833508" and got logged as a name
    # left plain. Scan the RESOLVED text instead, skip any @match
    # sitting inside a "<@...>" span, and skip digit-only matches
    # outright (an id is not a name).
    unresolved = sorted(
        {
            match.group(1).lower()
            for match in re.finditer(r"(?<!\w)@([A-Za-z0-9_]+)", resolved)
            if match.group(1).lower() not in mapping
            and match.group(1).lower() not in _SKIP_NAMES
            and not match.group(1).isdigit()
            and not (
                match.start() > 0 and resolved[match.start() - 1] == "<"
            )
        }
    )
    return resolved, resolved_names, unresolved


def resolve_mentions(text: str, members=None) -> str:
    """Replace literal "@Name" with "<@id>" for known members.

    `members` is a name -> id mapping (see member_map), an
    iterable of member objects, or None — the KNOWN_MEMBERS
    fallback resolves the bots and Darren even with no members
    at all. Names are matched longest-first and case-insensitively,
    so "@ARCHETRON" and "@archetron" both resolve, "@Nobody"
    stays as plain text, and "@everyone" / "@here" are never
    turned into pings. Already-formed "<@id>" mentions pass
    through untouched.
    """
    resolved, _, _ = resolve_mentions_with_report(text, members)
    return resolved
