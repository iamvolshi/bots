"""Tests for mention resolution: literal "@Name" -> real "<@id>".

Discord does not parse "@Username" text into a mention — only the
"<@user_id>" form renders as a blue pill. The model writes
"@ARCHETRON" as plain words, so a bot talking about another bot
just printed the name (seen live 2026-11-05, #volvabard).
No token, no network, no Discord connection.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.mentions import (
    KNOWN_MEMBERS,
    MENTIONS,
    member_map,
    resolve_mentions,
    resolve_mentions_with_report,
)

# Real VOLSHi ids from the live bots (2026-11-05).
MEMBERS = {"archetron": 1567893170962833508, "elara": 1567844654722846760}


def test_archetron_tag_becomes_real_mention():
    assert (
        resolve_mentions("@ARCHETRON hello", MEMBERS)
        == "<@1567893170962833508> hello"
    )


def test_elara_tag_mid_sentence_with_punctuation():
    assert (
        resolve_mentions("You were looking for me, @Elara.", MEMBERS)
        == "You were looking for me, <@1567844654722846760>."
    )


def test_unknown_name_stays_plain_text():
    assert resolve_mentions("@Nobody hello", MEMBERS) == "@Nobody hello"


def test_match_is_case_insensitive():
    assert (
        resolve_mentions("@archetron hi", MEMBERS)
        == "<@1567893170962833508> hi"
    )


def test_everyone_and_here_never_resolve():
    assert resolve_mentions("@everyone hello", MEMBERS) == "@everyone hello"
    assert resolve_mentions("@here hello", MEMBERS) == "@here hello"


def test_already_formed_mention_untouched():
    assert (
        resolve_mentions("<@1567893170962833508> hi", MEMBERS)
        == "<@1567893170962833508> hi"
    )


def test_trailing_punctuation_and_possessive_kept():
    assert (
        resolve_mentions("@ARCHETRON. Hello", MEMBERS)
        == "<@1567893170962833508>. Hello"
    )
    assert (
        resolve_mentions("@Elara's voice", MEMBERS)
        == "<@1567844654722846760>'s voice"
    )


def test_member_map_uses_display_name_and_username():
    class FakeMember:
        def __init__(self, user_id, display_name, name):
            self.id = user_id
            self.display_name = display_name
            self.name = name

    members = [
        FakeMember(1567893170962833508, "ARCHETRON", "archetron"),
        FakeMember(1567844654722846760, "Elara", "elara"),
    ]
    mapping = member_map(members)
    assert mapping["archetron"] == 1567893170962833508
    assert mapping["elara"] == 1567844654722846760
    # resolve_mentions also accepts member objects directly.
    assert (
        resolve_mentions("@Elara hi", members) == "<@1567844654722846760> hi"
    )


def test_allowed_mentions_permits_users_only():
    assert MENTIONS.users is True
    assert MENTIONS.everyone is False
    assert MENTIONS.roles is False


# Second failure (2026-11-05, 09:23, #volvabard): Elara on the
# fixed HEAD still printed "@Archetron" plain, because without
# Members intent the guild member cache holds only herself.
# The KNOWN_MEMBERS fallback must resolve with no members at all.


def test_known_member_resolves_with_empty_member_list():
    assert (
        resolve_mentions("@Archetron you left the door open again.", [])
        == "<@1567893170962833508> you left the door open again."
    )


def test_known_member_resolves_with_no_members_arg():
    assert resolve_mentions("@Elara hi", None) == "<@1567844654722846760> hi"


def test_known_member_case_variants_with_empty_cache():
    assert (
        resolve_mentions("@ArChEtRoN hi", [])
        == "<@1567893170962833508> hi"
    )
    assert (
        resolve_mentions("@ELARA hi", []) == "<@1567844654722846760> hi"
    )


def test_known_darren_aliases_resolve():
    assert (
        resolve_mentions("@HACKASS hi", [])
        == "<@1500742985783050280> hi"
    )
    assert (
        resolve_mentions("@Darren hi", [])
        == "<@1500742985783050280> hi"
    )


def test_unknown_name_stays_plain_with_empty_cache():
    assert resolve_mentions("@Nobody hello", []) == "@Nobody hello"
    assert resolve_mentions("@Nobody hello", None) == "@Nobody hello"


def test_known_members_map_holds_verified_ids():
    assert KNOWN_MEMBERS["archetron"] == 1567893170962833508
    assert KNOWN_MEMBERS["elara"] == 1567844654722846760
    assert KNOWN_MEMBERS["hackass"] == 1500742985783050280


def test_report_names_resolved_and_unresolved():
    resolved, resolved_names, unresolved = resolve_mentions_with_report(
        "@Archetron and @Nobody", []
    )
    assert resolved == "<@1567893170962833508> and @Nobody"
    assert resolved_names == ["archetron"]
    assert unresolved == ["nobody"]


def test_guild_member_wins_on_name_collision():
    # Live guild data overrides the static fallback for a name.
    assert (
        resolve_mentions("@Archetron hi", {"archetron": 999})
        == "<@999> hi"
    )


# Bug (a), 2026-11-05 live #volvabard: resolve_mentions_with_report()
# scanned the ORIGINAL text, so the digits inside an already-formed
# "<@1567893170962833508>" were reported as an unresolved
# "@1567893170962833508" — "mentions left plain (no id known)" for a
# mention that was already real. The scan now runs on the RESOLVED
# text, skips <@...> spans, and skips digit-only matches.


def test_already_formed_mention_not_reported_unresolved():
    resolved, resolved_names, unresolved = resolve_mentions_with_report(
        "<@1567893170962833508> hi", []
    )
    assert resolved == "<@1567893170962833508> hi"
    assert resolved_names == []
    assert unresolved == []


def test_mixed_formed_plain_and_unknown_reports_only_real_names():
    resolved, resolved_names, unresolved = resolve_mentions_with_report(
        "@Elara and <@1567893170962833508> and @Nobody", []
    )
    assert resolved == (
        "<@1567844654722846760> and <@1567893170962833508> and @Nobody"
    )
    assert resolved_names == ["elara"]
    assert unresolved == ["nobody"]


def test_digit_only_match_never_reported_unresolved():
    _, _, unresolved = resolve_mentions_with_report("@12345 hi", [])
    assert unresolved == []
    _, _, unresolved = resolve_mentions_with_report(
        "call me @12345 or @Nobody", []
    )
    assert unresolved == ["nobody"]
