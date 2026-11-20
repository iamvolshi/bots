"""K-record round-trip tests: boot -> interact -> exit -> restart -> resume.

No token, no network, no Discord connection, no model. The bar
for this repo (handoff section 14): a restart must resume — same
KID, same tick run, prior turns readable, record append-only,
tamper refused.
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.engines import EngineLoop
from bot.engines.katie import KatieError

DARREN = 1500742985783050280


def _exchange(loop, channel_id, user_text, reply):
    ctx = loop.run(
        user_text=user_text, channel_id=channel_id, trigger="reply",
        author_id=DARREN, author_name="Darren",
    )
    loop.record_reply(
        channel_id=channel_id, reply=reply, ctx=ctx,
        author_name="ARCHETRON",
    )
    return ctx


def test_round_trip_boot_interact_exit_restart_resume(tmp_path):
    data_dir = tmp_path / "archetron"

    # Boot 1: fresh kernel, born once.
    loop1 = EngineLoop(data_dir=data_dir)
    resume1 = loop1.boot()
    assert resume1.turns_total == 0
    assert resume1.chain_ok is True
    kid1 = resume1.kid
    assert len(kid1) == 32

    # Interact: two exchanges in #volvabard (channel 111).
    ctx1 = _exchange(
        loop1, 111, "I love prog rock, Rush especially",
        "Noted. Rush it is.",
    )
    assert ctx1.record.kid != kid1  # the turn's own KID
    assert loop1.katie.kid_number(ctx1.record.kid) == 1
    assert ctx1.stamp.tick == 0
    _exchange(loop1, 111, "what else is on today?", "Not much. You?")

    # ELLE derived the preference from the first exchange.
    assert any(
        "loves prog rock" in lesson for lesson in loop1.elle.lessons()
    )

    # ERIE answers from the durable pool, with provenance.
    probe = loop1.run(
        user_text="what prog rock do I like?", channel_id=111,
        trigger="reply", author_id=DARREN, author_name="Darren",
    )
    assert probe.erie.found is True
    assert probe.erie.hits[0].kid == ctx1.record.kid
    assert "Rush" in probe.erie.hits[0].text

    # Snapshot the record file, then exit-append and stop.
    record_path = data_dir / "k-record.jsonl"
    snapshot = record_path.read_bytes()
    snapshot_lines = snapshot.decode("utf-8").splitlines()
    last_tick_loop1 = loop1.tempe.tick
    loop1.exit_append("test shutdown")

    # Boot 2: a NEW instance, same data dir. Resume, not rebirth.
    loop2 = EngineLoop(data_dir=data_dir)
    resume2 = loop2.boot()
    assert resume2.kid == kid1  # same kernel KID
    assert resume2.chain_ok is True
    assert resume2.sessions == 1  # the exit record is there
    assert resume2.turns_total == 5  # 3 user + 2 assistant turns
    assert resume2.lessons == loop1.elle.lessons()  # lessons survived
    assert loop2.tempe.tick >= last_tick_loop1  # tick continued

    # Prior turns are readable: the persona knows what was said.
    prior = loop2.resume_turns(111)
    assert any("Rush" in turn["content"] for turn in prior)
    assert prior[0]["role"] == "user"

    # Append-only: the file only grew, and every old line is
    # byte-identical to the snapshot (no rewrite).
    after = record_path.read_bytes().decode("utf-8").splitlines()
    assert len(after) > len(snapshot_lines)
    assert after[: len(snapshot_lines)] == snapshot_lines

    # The chain still verifies after the restart.
    ok, detail = loop2.katie.verify_chain()
    assert ok is True
    assert "chain intact" in detail

    # A new turn after resume continues the k sequence.
    ctx_new = loop2.run(
        user_text="and Rush again", channel_id=111, trigger="reply",
        author_id=DARREN, author_name="Darren",
    )
    assert ctx_new.record.k_start == len(after)
    assert ctx_new.stamp.tick >= last_tick_loop1


def test_two_personas_never_share_a_record(tmp_path):
    a = EngineLoop(data_dir=tmp_path / "archetron")
    a.boot()
    _exchange(a, 111, "I love prog rock", "Noted.")
    b = EngineLoop(data_dir=tmp_path / "elara")
    resume_b = b.boot()
    assert resume_b.kid != a.katie.kid.tag
    assert resume_b.turns_total == 0
    assert b.katie.turns() == []


def test_tampered_chain_refuses_to_boot(tmp_path):
    data_dir = tmp_path / "archetron"
    loop = EngineLoop(data_dir=data_dir)
    loop.boot()
    _exchange(loop, 111, "I love prog rock", "Noted.")
    _exchange(loop, 111, "hello again", "Hello.")
    record_path = data_dir / "k-record.jsonl"
    lines = record_path.read_text().splitlines()
    tampered = json.loads(lines[0])
    tampered["content"] = "I love smooth jazz"  # rewrite history
    lines[0] = json.dumps(tampered, sort_keys=True)
    record_path.write_text("\n".join(lines) + "\n")

    loop2 = EngineLoop(data_dir=data_dir)
    with pytest.raises(KatieError, match="tamper|mismatch|break"):
        loop2.boot()


def test_torn_last_line_is_dropped_not_fatal(tmp_path):
    data_dir = tmp_path / "archetron"
    loop = EngineLoop(data_dir=data_dir)
    loop.boot()
    _exchange(loop, 111, "I love prog rock", "Noted.")
    record_path = data_dir / "k-record.jsonl"
    with record_path.open("a", encoding="utf-8") as fh:
        fh.write('{"event_id": "half-written')  # crash mid-append

    loop2 = EngineLoop(data_dir=data_dir)
    resume2 = loop2.boot()
    assert resume2.torn_dropped == 1
    assert resume2.turns_total == 2
    assert resume2.chain_ok is True


def test_regrade_appends_never_rewrites(tmp_path):
    from bot.engines.tempe import TempeSocket

    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    ctx = loop.run(
        user_text="I love prog rock", channel_id=111, trigger="reply",
        author_id=DARREN, author_name="Darren",
    )
    before = (tmp_path / "archetron" / "k-record.jsonl").read_bytes()
    regraded = loop.katie.regrade(
        stamp=TempeSocket().stamp(), event_id=ctx.record.event_id,
        authority=9, reason="Darren confirmed it",
    )
    assert regraded.authority == 9
    assert abs(regraded.trust - 1.0) < 1e-9
    after = (tmp_path / "archetron" / "k-record.jsonl").read_bytes()
    # The old lines are untouched; one line was appended.
    assert after.startswith(before)
    assert len(after.decode("utf-8").splitlines()) == len(
        before.decode("utf-8").splitlines()
    ) + 1
    ok, _ = loop.katie.verify_chain()
    assert ok is True
    with pytest.raises(KatieError):
        loop.katie.regrade(
            stamp=TempeSocket().stamp(), event_id="no-such-event",
            authority=9, reason="bad",
        )
