"""ELLE revokes and promotes; KATIE owns the KIDs and appends every change.

Real loop on tmp dirs. Nothing is ever edited or deleted: every change
in standing is a new regrade entry, and the old entry stays for audit.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop
from bot.engines.elle import ElleEngine, source_promotions
from bot.engines.katie import (
    STATE_MATURE, STATE_REVOKED, SUBJECT_REGRADE, KatieError, KatieKernel,
)
from bot.engines.tempe import TempeSocket
from bot.persona import load_cartridge

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"


def kernel(tmp_path: Path) -> tuple[KatieKernel, TempeSocket]:
    k = KatieKernel(data_dir=tmp_path / "k")
    k.boot(birth_tick=0)
    return k, TempeSocket()


def say(loop: EngineLoop, text: str, reply: str = "Noted."):
    ctx = loop.run(user_text=text, channel_id=1, trigger="test", author_name="Darren")
    loop.record_reply(channel_id=1, reply=reply, ctx=ctx, author_name="Frankenstein")
    return ctx


# -- KATIE: ingestion trust, revoke, standing --------------------------------


def test_a_book_enters_mature_at_8(tmp_path):
    k, t = kernel(tmp_path)
    r = k.register_source(stamp=t.stamp(), subject="frankenstein-letter-1", content="LETTER I.",
                          author_name="Mary Shelley", reason="r", evidence=["e"])
    assert (r.state, r.authority) == (STATE_MATURE, 8)
    with pytest.raises(KatieError, match="source type"):
        k.register_source(stamp=t.stamp(), subject="x", content="y", author_name="z",
                          reason="r", evidence=[], source_type="rumour")


def test_revoke_appends_revoked_at_0_and_keeps_the_old_entry(tmp_path):
    k, t = kernel(tmp_path)
    turn = k.register_turn(stamp=t.stamp(), channel_id=1, role="user", content="I love prog rock")
    before = turn.to_line()
    rev = k.revoke(stamp=t.stamp(), event_id=turn.event_id, reason="ELLE: superseded")
    assert (rev.subject, rev.state, rev.authority) == (SUBJECT_REGRADE, STATE_REVOKED, 0)
    assert rev.supersedes == turn.event_id and rev.evidence == [turn.event_id]
    assert k.kid_number(rev.kid) == 2  # the revocation is a thing, with its own KID
    assert k.standing(turn) == (STATE_REVOKED, 0)
    assert k.revoked() == {turn.event_id}
    assert k.entries()[0].to_line() == before  # never edited
    again = KatieKernel(data_dir=tmp_path / "k")
    again.boot(birth_tick=0)
    assert again.verify_chain() == (True, "2 entries, chain intact")
    assert again.revoked() == {turn.event_id}


def test_trust_and_revocation_are_independent(tmp_path):
    """Q1: a 0 is a trust, REVOKED is a state. A 0 alone is not a revocation."""
    k, t = kernel(tmp_path)
    turn = k.register_turn(stamp=t.stamp(), channel_id=1, role="user", content="hi")
    k.regrade(stamp=t.stamp(), event_id=turn.event_id, authority=0, reason="lost trust")
    assert k.standing(turn)[1] == 0 and k.revoked() == set()


def test_standing_is_the_latest_regrade_and_a_regrade_is_never_regraded(tmp_path):
    k, t = kernel(tmp_path)
    turn = k.register_turn(stamp=t.stamp(), channel_id=1, role="user", content="hi")
    first = k.regrade(stamp=t.stamp(), event_id=turn.event_id, authority=7, reason="a")
    k.regrade(stamp=t.stamp(), event_id=turn.event_id, authority=8, reason="b", state=STATE_MATURE)
    assert k.standing(turn) == (STATE_MATURE, 8)
    assert k.standing(first) == (first.state, first.authority)
    with pytest.raises(KatieError, match="not a regrade"):
        k.regrade(stamp=t.stamp(), event_id=first.event_id, authority=1, reason="x")
    with pytest.raises(KatieError, match="state"):
        k.regrade(stamp=t.stamp(), event_id=turn.event_id, authority=1, reason="x", state="WILD")


# -- ELLE: supersession, through KATIE --------------------------------------------


def test_a_reversed_preference_revokes_the_old_belief(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    old = say(loop, "I love prog rock").record
    assert "Darren loves prog rock" in loop.elle.lessons()
    new = say(loop, "I hate prog rock").record
    # KATIE revoked the old belief; ELLE's new lesson replaced the old one.
    assert loop.katie.standing(old)[0] == STATE_REVOKED
    assert loop.katie.standing(new)[0] != STATE_REVOKED
    rev = next(e for e in loop.katie.entries() if e.subject == SUBJECT_REGRADE)
    assert rev.supersedes == old.event_id
    assert rev.reason == "ELLE: superseded by the lesson 'Darren hates prog rock' (was 'Darren loves prog rock')"
    assert "Darren hates prog rock" in loop.elle.lessons()
    assert "Darren loves prog rock" not in loop.elle.lessons()
    # It no longer shapes the prompt: not a hit, not history, not a lesson.
    ctx = loop.run(user_text="prog rock?", channel_id=1, trigger="test", author_name="Darren")
    assert old.event_id not in {h.event_id for h in ctx.erie.hits}
    assert new.event_id in {h.event_id for h in ctx.erie.hits}
    assert "I love prog rock" not in [t["content"] for t in loop.resume_turns(1)]
    assert "I love prog rock" not in ctx.to_text()
    # It stays in the record for audit.
    assert old in loop.katie.entries()


def test_supersession_survives_a_restart(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    say(loop, "I love prog rock")
    say(loop, "I hate prog rock")
    again = EngineLoop(data_dir=tmp_path / "e")
    again.boot()
    assert "Darren loves prog rock" not in again.elle.lessons()
    assert "Darren hates prog rock" in again.elle.lessons()
    assert len(again.katie.revoked()) == 1
    # Reasoning again over the same turns revokes nothing new.
    say(again, "hello")
    assert len(again.katie.revoked()) == 1


def test_no_revocation_without_a_reversal_or_a_learned_lesson(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    say(loop, "I love prog rock")
    say(loop, "I adore prog rock")  # same sign: no reversal
    say(loop, "I hate jazz")  # another thing
    assert loop.katie.revoked() == set()
    # A reversal ELLE's judgment did not conclude is no lesson: nothing is revoked.
    gray = EngineLoop(data_dir=tmp_path / "g", elle_judge=lambda text, rule: "GRAY")
    gray.boot()
    say(gray, "I love prog rock")
    say(gray, "I hate prog rock")
    assert gray.katie.revoked() == set()


def test_another_persons_reversal_is_not_a_supersession():
    elle = ElleEngine()
    elle._lessons.append("Elara hates prog rock")  # learned, by another person
    history = [
        {"role": "user", "content": "I love prog rock", "author_name": "Darren", "event_id": "a"},
        {"role": "user", "content": "I hate prog rock", "author_name": "Elara", "event_id": "b"},
    ]
    assert elle.supersessions(history=history) == []


# -- ELLE: known sources go to 8, through KATIE -----------------------------------


def legacy_seed(tmp_path: Path) -> Path:
    """A record from before ingestion trust: the novel at WILD 5 (the old append path)."""
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    k = KatieKernel(data_dir=tmp_path / "legacy")
    k.boot(birth_tick=0)
    t = TempeSocket(state_path=tmp_path / "legacy" / "tempe-state.json")
    seeded = KatieKernel(data_dir=data)
    seeded.boot(birth_tick=0)
    for e in seeded.entries():
        k._append(stamp=t.stamp(), subject=e.subject, state="WILD", reason=e.reason, channel_id=0,
                  content=e.content, author_name=e.author_name, authority=5, evidence=e.evidence)
    return tmp_path / "legacy"


def test_live_book_entries_at_5_are_promoted_to_8_on_the_next_turn(tmp_path):
    data = legacy_seed(tmp_path)
    loop = EngineLoop(data_dir=data)
    loop.boot()
    assert {loop.katie.standing(e) for e in loop.katie.sources()} == {("WILD", 5)}
    ctx = loop.run(user_text="a female of another sex, as hideous as myself", channel_id=1, trigger="test")
    assert {loop.katie.standing(e) for e in loop.katie.sources()} == {(STATE_MATURE, 8)}
    regrades = [e for e in loop.katie.entries() if e.subject == SUBJECT_REGRADE]
    assert len(regrades) == 29  # the novel's 27 and the two biographies
    assert regrades[0].reason == "ELLE: a known source (book) stands at 8; promoted from 5"
    # The original lines are untouched; the hit is served at its standing.
    assert {(e.state, e.authority) for e in loop.katie.sources()} == {("WILD", 5)}
    assert "authority 8 of 9" in ctx.erie_text()
    # Already at 8: the next turn promotes nothing.
    loop.run(user_text="hello", channel_id=1, trigger="test")
    assert len([e for e in loop.katie.entries() if e.subject == SUBJECT_REGRADE]) == 29


def test_only_an_unrevoked_source_below_its_trust_is_promoted():
    out = source_promotions(
        [{"event_id": "a", "source_type": "book", "state": "REVOKED", "authority": 0},
         {"event_id": "b", "source_type": "book", "state": "MATURE", "authority": 8},
         {"event_id": "c", "source_type": "book", "state": "WILD", "authority": 5}],
        {"book": 8},
    )
    assert [(p.event_id, p.authority) for p in out] == [("c", 8)]


def test_a_revoked_source_leaves_the_pool(tmp_path):
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    loop = EngineLoop(data_dir=data)
    loop.boot()
    ch16 = next(e for e in loop.katie.sources() if e.subject == "frankenstein-chapter-16")
    loop.katie.revoke(stamp=loop.tempe.stamp(), event_id=ch16.event_id, reason="test")
    ctx = loop.run(user_text="a female of another sex, as hideous as myself", channel_id=1, trigger="test")
    assert ch16.event_id not in {h.event_id for h in ctx.erie.hits}
    assert loop.katie.standing(ch16)[0] == STATE_REVOKED  # still revoked: not promoted back


# -- audit: the connector shows the original and the revocation -----------------


def test_the_audit_shows_the_original_and_its_revocation(tmp_path):
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    c = conn.boot_connector(persona, tmp_path / "entity", lambda *a: "Noted.", resolve=lambda m, r: route)
    c.chat({"message": "I love prog rock", "persona": "Frankenstein", "register": "book"})
    c.chat({"message": "I hate prog rock", "persona": "Frankenstein", "register": "book"})
    entries = c.entries()
    revocation = next(e for e in entries if e["subject"] == "regrade")
    assert revocation["state"] == "REVOKED" and revocation["authority"] == 0
    assert revocation["reason"] == ("ELLE: superseded by the lesson 'Audit UI hates prog rock' "
                                    "(was 'Audit UI loves prog rock')")
    chain = c.chain(1, "turn")  # KID 1: the first message
    assert [e["state"] for e in chain] == ["WILD", "REVOKED"]
    assert chain[1]["reason"].startswith("ELLE: superseded by the lesson")


# -- review round 1 ----------------------------------------------------------------


def test_a_flip_flop_is_learned_each_time(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    first = say(loop, "I love prog rock").record
    second = say(loop, "I hate prog rock").record
    third = say(loop, "I love prog rock").record
    assert loop.katie.revoked() == {first.event_id, second.event_id}
    assert loop.katie.standing(third)[0] != STATE_REVOKED
    assert "Darren loves prog rock" in loop.elle.lessons()
    assert "Darren hates prog rock" not in loop.elle.lessons()
    again = EngineLoop(data_dir=tmp_path / "e")
    again.boot()
    assert "Darren loves prog rock" in again.elle.lessons()
    assert "Darren hates prog rock" not in again.elle.lessons()


def test_a_revocation_stands(tmp_path):
    k, t = kernel(tmp_path)
    turn = k.register_turn(stamp=t.stamp(), channel_id=1, role="user", content="hi")
    k.revoke(stamp=t.stamp(), event_id=turn.event_id, reason="r")
    with pytest.raises(KatieError, match="revoked"):
        k.regrade(stamp=t.stamp(), event_id=turn.event_id, authority=8, reason="back", state=STATE_MATURE)
    with pytest.raises(KatieError, match="revoked"):
        k.revoke(stamp=t.stamp(), event_id=turn.event_id, reason="again")
    assert len(k.entries()) == 2


def test_a_crash_between_elle_and_katie_heals_on_the_next_turn(tmp_path, monkeypatch):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    old = say(loop, "I love prog rock").record

    def crash(**_kw):
        raise RuntimeError("process died")

    monkeypatch.setattr(loop.katie, "revoke", crash)
    with pytest.raises(RuntimeError):
        say(loop, "I hate prog rock")
    monkeypatch.undo()
    restarted = EngineLoop(data_dir=tmp_path / "e")
    restarted.boot()
    assert "Darren loves prog rock" not in restarted.elle.lessons()  # ELLE's line landed
    assert restarted.katie.revoked() == set()  # KATIE's did not
    say(restarted, "hello")
    assert restarted.katie.revoked() == {old.event_id}
