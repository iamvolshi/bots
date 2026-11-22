"""Per-thing KIDs (Darren, 2026-11-20): one thing, one KID, minted at birth.

Every record line here is written by the kernel's own append path.
The refusal tests move whole files a real kernel wrote; none edits a line.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.engines import EngineLoop
from bot.engines.katie import KIDMAP_FILE, KatieError, KatieKernel
from bot.engines.tempe import TempeSocket

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"


def born(tmp_path: Path, name: str = "k") -> tuple[KatieKernel, TempeSocket]:
    data = tmp_path / name
    tempe = TempeSocket(state_path=data / "tempe-state.json")
    katie = KatieKernel(data_dir=data)
    katie.boot(birth_tick=tempe.tick)
    return katie, tempe


def turn(katie: KatieKernel, tempe: TempeSocket, text: str):
    return katie.register_turn(
        stamp=tempe.stamp(), channel_id=1, role="user", content=text,
        author_name="Darren",
    )


# -- minting -------------------------------------------------------------------


def test_two_appends_mint_two_kids_numbered_in_birth_order(tmp_path):
    katie, tempe = born(tmp_path)
    a, b = turn(katie, tempe, "one"), turn(katie, tempe, "two")
    assert a.kid != b.kid
    assert katie.kid.tag not in (a.kid, b.kid)  # the recorder's KID is apart
    assert (katie.kid_number(a.kid), katie.kid_number(b.kid)) == (1, 2)
    assert katie.kidmap() == {1: a.kid, 2: b.kid}
    assert katie.kid_number(katie.kid.tag) is None  # the kernel takes no number


def test_a_things_kid_is_minted_at_its_birth_tick(tmp_path):
    from bot.engines.kid import kid_split

    katie, tempe = born(tmp_path)
    turn(katie, tempe, "zero")
    rec = turn(katie, tempe, "one")
    assert kid_split(rec.kid)[0] == rec.tick == 1


def test_every_kind_of_entry_is_a_thing(tmp_path):
    katie, tempe = born(tmp_path)
    t = turn(katie, tempe, "hi")
    s = katie.register_session(stamp=tempe.stamp(), reason="boot")
    r = katie.regrade(stamp=tempe.stamp(), event_id=t.event_id, authority=7, reason="x")
    src = katie.register_source(
        stamp=tempe.stamp(), subject="frankenstein-letter-1", content="LETTER I.",
        author_name="Mary Shelley", reason="r", evidence=["e"],
    )
    assert [katie.kid_number(e.kid) for e in (t, s, r, src)] == [1, 2, 3, 4]


# -- persistence and load --------------------------------------------------------


def test_kidmap_survives_restart_and_numbers_are_stable(tmp_path):
    katie, tempe = born(tmp_path)
    recs = [turn(katie, tempe, f"t{i}") for i in range(3)]
    before = katie.kidmap()
    again = KatieKernel(data_dir=tmp_path / "k")
    again.boot(birth_tick=0)
    assert again.kidmap() == before
    assert [again.kid_number(e.kid) for e in again.entries()] == [1, 2, 3]
    assert again.verify_chain() == (True, "3 entries, chain intact")
    nxt = turn(again, TempeSocket(state_path=tmp_path / "k" / "tempe-state.json"), "t3")
    assert again.kid_number(nxt.kid) == 4
    assert [r.kid for r in recs] == [before[1], before[2], before[3]]


def test_a_foreign_kid_refuses_the_boot(tmp_path):
    ours, tempe = born(tmp_path, "ours")
    turn(ours, tempe, "ours")
    theirs, tempe2 = born(tmp_path, "theirs")
    turn(theirs, tempe2, "theirs")
    # Our kernel and kidmap, their record: the line's kid is not ours.
    shutil.copyfile(tmp_path / "theirs" / "k-record.jsonl", tmp_path / "ours" / "k-record.jsonl")
    with pytest.raises(KatieError, match="kid mismatch"):
        KatieKernel(data_dir=tmp_path / "ours").boot(birth_tick=0)


def test_a_record_without_its_kidmap_refuses_the_boot(tmp_path):
    katie, tempe = born(tmp_path)
    turn(katie, tempe, "hi")
    (tmp_path / "k" / KIDMAP_FILE).unlink()
    with pytest.raises(KatieError, match="kid mismatch"):
        KatieKernel(data_dir=tmp_path / "k").boot(birth_tick=0)


def test_a_mint_whose_entry_never_landed_is_dropped(tmp_path):
    katie, tempe = born(tmp_path)
    turn(katie, tempe, "hi")
    katie._mint_thing_kid(tempe.tick)  # crash after the mint, before the write
    again = KatieKernel(data_dir=tmp_path / "k")
    again.boot(birth_tick=0)
    assert len(again.kidmap()) == 1
    assert len((tmp_path / "k" / KIDMAP_FILE).read_text().splitlines()) == 1
    nxt = turn(again, tempe, "next")
    assert again.kid_number(nxt.kid) == 2


def test_legacy_lines_load_only_as_a_prefix(tmp_path, monkeypatch):
    katie, tempe = born(tmp_path)
    # The pre-doctrine append path: every line carries the kernel's tag.
    with monkeypatch.context() as m:
        m.setattr(KatieKernel, "_mint_thing_kid", lambda self, _tick: self.kid.tag)
        turn(katie, tempe, "old one")
        turn(katie, tempe, "old two")
    new = turn(katie, tempe, "new")
    again = KatieKernel(data_dir=tmp_path / "k")
    again.boot(birth_tick=0)
    assert [again.kid_number(e.kid) for e in again.entries()] == [None, None, 1]
    assert again.kidmap() == {1: new.kid}
    # The kernel's tag after a per-thing line is refused.
    with monkeypatch.context() as m:
        m.setattr(KatieKernel, "_mint_thing_kid", lambda self, _tick: self.kid.tag)
        turn(again, tempe, "late legacy")
    with pytest.raises(KatieError, match="kid mismatch"):
        KatieKernel(data_dir=tmp_path / "k").boot(birth_tick=0)


# -- the seed (A1, A2) -------------------------------------------------------------


def seed_loop(tmp_path: Path) -> EngineLoop:
    data = tmp_path / "entity"
    assert conn.seed_live_record(data)
    loop = EngineLoop(data_dir=data)
    loop.boot()
    return loop


def test_seed_chapters_are_kids_1_to_27(tmp_path):
    loop = seed_loop(tmp_path)
    entries = loop.katie.entries()
    assert len(entries) == 29  # the novel's 27, then the two biographies
    assert [loop.katie.kid_number(e.kid) for e in entries] == list(range(1, 30))
    assert len({e.kid for e in entries}) == 29
    kernel = json.loads((SEED / "katie-state.json").read_text())["kid_tag"]
    assert all(e.kid != kernel for e in entries)
    assert loop.katie.kid.tag == kernel


def test_a_new_turn_after_the_seed_gets_28_and_29(tmp_path):
    loop = seed_loop(tmp_path)
    ctx = loop.run(user_text="hello", channel_id=1, trigger="test")
    loop.record_reply(channel_id=1, reply="hi", ctx=ctx)
    numbers = [loop.katie.kid_number(e.kid) for e in loop.katie.entries()[-2:]]
    assert numbers == [30, 31]


def test_connector_serves_per_thing_numbers_from_the_seed(tmp_path):
    data = tmp_path / "entity"
    conn.seed_live_record(data)
    c = conn.boot_connector(conn.mask_seam.load_masks(ROOT / "cartridges"), data,
                            lambda *a: "unused")
    entries = c.entries()
    # The 29 sources, then Curator's 29 folders filed at boot (KIDs 30-58).
    assert [e["kid"] for e in entries] == list(range(1, 59))
    assert [e["subject"] for e in entries][:2] == ["frankenstein-letter-1", "frankenstein-letter-2"]
    assert entries[29]["subject"] == "curator-folder-frankenstein-letter-1"
    kidmap = c.kidmap()
    assert sorted(int(n) for n in kidmap) == list(range(1, 59))
    assert c.kid_tag not in kidmap.values()
    chain = c.chain(16 + 4, "frankenstein-chapter-16")  # letters are 1-4
    assert [e["subject"] for e in chain] == ["frankenstein-chapter-16"]
    assert chain[0]["kid"] == 20


# -- crash recovery (review round 1) -------------------------------------------------


def test_a_torn_kidmap_tail_is_repaired_before_the_next_mint(tmp_path):
    katie, tempe = born(tmp_path)
    turn(katie, tempe, "hi")
    path = tmp_path / "k" / KIDMAP_FILE
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"number": 2, "ta')  # crash mid-mint
    again = KatieKernel(data_dir=tmp_path / "k")
    again.boot(birth_tick=0)
    tempe2 = TempeSocket(state_path=tmp_path / "k" / "tempe-state.json")
    a, b = turn(again, tempe2, "two"), turn(again, tempe2, "three")
    third = KatieKernel(data_dir=tmp_path / "k")
    third.boot(birth_tick=0)  # boots: no torn bytes left mid-file
    assert [third.kid_number(e.kid) for e in third.entries()] == [1, 2, 3]
    assert third.kidmap()[2] == a.kid and third.kidmap()[3] == b.kid


def test_a_failed_record_write_gives_its_kid_back(tmp_path, monkeypatch):
    katie, tempe = born(tmp_path)
    turn(katie, tempe, "one")
    real_open = Path.open

    def failing_open(self, *args, **kwargs):
        if self.name == "k-record.jsonl":
            raise OSError("disk full")
        return real_open(self, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", failing_open)
        with pytest.raises(OSError, match="disk full"):
            turn(katie, tempe, "lost")
    assert len(katie.kidmap()) == 1
    nxt = turn(katie, tempe, "two")
    assert katie.kid_number(nxt.kid) == 2
    again = KatieKernel(data_dir=tmp_path / "k")
    again.boot(birth_tick=0)
    assert [again.kid_number(e.kid) for e in again.entries()] == [1, 2]


def test_legacy_lines_are_reachable_as_kid_0(tmp_path, monkeypatch):
    persona = conn.mask_seam.load_masks(ROOT / "cartridges")
    data = tmp_path / "entity"
    loop = EngineLoop(data_dir=data)
    loop.boot()
    with monkeypatch.context() as m:
        m.setattr(KatieKernel, "_mint_thing_kid", lambda self, _tick: self.kid.tag)
        turn(loop.katie, loop.tempe, "old")
    turn(loop.katie, loop.tempe, "new")
    c = conn.boot_connector(persona, data, lambda *a: "unused")
    # The two turns, then Curator's "turn" folder filed at boot (KID 2).
    assert [e["kid"] for e in c.entries()] == [0, 1, 2]
    assert [e["kid"] for e in c.chain(0, "turn")] == [0]
    assert [e["kid"] for e in c.chain(1, "turn")] == [1]


def test_kid_0_is_unknown_without_legacy_lines(tmp_path):
    data = tmp_path / "entity"
    conn.seed_live_record(data)
    c = conn.boot_connector(conn.mask_seam.load_masks(ROOT / "cartridges"), data,
                            lambda *a: "unused")
    with pytest.raises(conn.ConnectorError):
        c.chain(0, "turn")
