"""Curator files the record into subject folders; ERIE reads its catalog.

Real kernel and connector on tmp dirs; the model reply is a stub (a test
double). Every folder goes in through KATIE's append path, born with its
own KID; a change is a new folder that supersedes the old one.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop, curator
from bot.engines.katie import FOLDER_PREFIX, KatieKernel
from bot.persona import load_cartridge

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"


def seeded_loop(tmp_path: Path) -> EngineLoop:
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    loop = EngineLoop(data_dir=data)
    loop.boot()
    return loop


def folders(katie: KatieKernel):
    return [e for e in katie.entries() if e.subject.startswith(FOLDER_PREFIX)]


def test_one_folder_per_subject_each_with_its_own_kid(tmp_path):
    loop = seeded_loop(tmp_path)
    report = curator.file_record(loop.katie, loop.tempe)
    assert [f.action for f in report] == ["filed"] * 29  # the novel's 27, the two biographies
    made = folders(loop.katie)
    assert len(made) == 29
    assert [f.subject for f in made][:2] == ["curator-folder-frankenstein-letter-1",
                                            "curator-folder-frankenstein-letter-2"]
    assert [loop.katie.kid_number(f.kid) for f in made] == list(range(30, 59))
    ch16 = next(f for f in made if f.subject == "curator-folder-frankenstein-chapter-16")
    assert ch16.content == "Curator folder: frankenstein-chapter-16\nentries: 1\nKIDs: 20"
    assert ch16.reason == "Curator filed folder for frankenstein-chapter-16"
    assert ch16.evidence == ["frankenstein-chapter-16"]
    assert (ch16.state, ch16.authority, ch16.author_name) == ("WILD", 5, "Curator")
    assert loop.katie.verify_chain() == (True, "58 entries, chain intact")


def test_filing_is_idempotent(tmp_path):
    loop = seeded_loop(tmp_path)
    curator.file_record(loop.katie, loop.tempe)
    second = curator.file_record(loop.katie, loop.tempe)
    assert {f.action for f in second} == {"skipped"}
    assert len(folders(loop.katie)) == 29


def test_bookkeeping_is_never_filed(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    t = loop.katie.register_turn(stamp=loop.tempe.stamp(), channel_id=1, role="user", content="hi")
    loop.katie.regrade(stamp=loop.tempe.stamp(), event_id=t.event_id, authority=7, reason="r")
    loop.exit_append("test")
    curator.file_record(loop.katie, loop.tempe)
    assert [f.subject for f in folders(loop.katie)] == ["curator-folder-turn"]


def test_a_changed_folder_supersedes_and_the_old_one_stays(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    loop.katie.register_turn(stamp=loop.tempe.stamp(), channel_id=1, role="user", content="one")
    curator.file_record(loop.katie, loop.tempe)
    old = folders(loop.katie)[0]
    old_line = old.to_line()
    loop.katie.register_turn(stamp=loop.tempe.stamp(), channel_id=1, role="user", content="two")
    report = curator.file_record(loop.katie, loop.tempe)
    assert [f.action for f in report] == ["refiled"]
    old_now, new = folders(loop.katie)
    assert old_now.to_line() == old_line  # never edited
    assert new.supersedes == old.event_id
    assert new.content == "Curator folder: turn\nentries: 2\nKIDs: 1, 3"
    assert new.reason == "Curator re-filed folder for turn: its index changed"
    assert loop.katie.kid_number(new.kid) != loop.katie.kid_number(old.kid)
    # ERIE's catalog holds the newest folder only.
    assert [p["event_id"] for p in curator.catalog_pool(loop.katie)] == [new.event_id]
    again = KatieKernel(data_dir=tmp_path / "e")
    again.boot(birth_tick=0)
    assert again.verify_chain()[0]


def test_folders_stay_out_of_the_persona_pool(tmp_path):
    loop = seeded_loop(tmp_path)
    curator.file_record(loop.katie, loop.tempe)
    pool_ids = {p["event_id"] for p in loop._pool()}
    assert not pool_ids & {f.event_id for f in folders(loop.katie)}
    assert len(pool_ids) == 27


# -- the connector ------------------------------------------------------------------


@pytest.fixture
def served(tmp_path):
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    c = conn.boot_connector(persona, data, lambda *a: "stub reply", resolve=lambda m, r: route)
    return c


def test_boot_files_the_seeded_record(served):
    entries = served.entries()
    assert len(entries) == 58
    assert sum(e["subject"].startswith(FOLDER_PREFIX) for e in entries) == 29


def test_curator_file_reports_and_files_new_turns(served):
    again = served.curator_file()
    assert (again["filed"], again["refiled"], again["skipped"]) == (0, 0, 29)
    served.chat({"message": "hello", "persona": "Frankenstein", "register": "book"})
    after = served.curator_file()
    assert (after["filed"], after["refiled"], after["skipped"]) == (1, 0, 29)
    turn = next(f for f in after["folders"] if f["subject"] == "turn")
    assert turn["action"] == "filed" and isinstance(turn["kid"], int) and turn["event_id"]
    assert set(after["folders"][0]) == {"subject", "kid", "event_id", "action"}


def test_curator_ask_answers_from_the_catalog(served):
    assert served.curator_ask({"question": "turn"})["found"] is False  # no turn folder yet
    served.chat({"message": "hello", "persona": "Frankenstein", "register": "book"})
    served.curator_file()
    turn = served.curator_ask({"question": "turn"})
    assert turn["found"] is True and turn["text"].startswith("Curator folder: turn")
    hit = served.curator_ask({"question": "frankenstein letter"})
    assert hit["found"] is True and hit["state"] == "found"
    assert hit["text"].startswith("Curator folder: frankenstein-letter-")
    assert hit["provenance"] and hit["provenance"][0]["source"].endswith(", Curator")
    nothing = served.curator_ask({"question": "zorbleflux"})
    assert nothing == {"found": False, "question": "zorbleflux", "state": "not_found", "text": "", "provenance": []}
    with pytest.raises(conn.ConnectorError):
        served.curator_ask({"question": "  "})


def test_curator_never_touches_the_chat_path(served):
    turn = served.chat({"message": "Introduce yourself", "persona": "Frankenstein", "register": "movie"})
    assert turn["engines"]["arche"]["reply"] == "stub reply"
    folder_ids = {e["id"] for e in served.entries() if e["subject"].startswith(FOLDER_PREFIX)}
    hits = {p["content"] for p in turn["engines"]["erie"]["provenance"]}
    assert not hits & folder_ids  # a persona's ERIE never serves a folder
