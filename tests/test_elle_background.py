"""ELLE works the record on her own schedule (OCME-016-hack).

Real connector on a tmp data dir. The model reply, ELLE's judge and her
reasoner are stubs (test doubles); the record store is an in-memory double.
A turn is written straight to the record (no /chat), the way something other
than a chat would.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from bot import connector as conn
from bot.config import Route
from bot.elle_worker import STATE_FILE
from bot.persona import load_cartridge
from bot.record_store import restore
from tests.test_record_store import MemoryStoreStub

ROOT = Path(__file__).resolve().parent.parent
ROUTE = Route(provider="stub", model="stub-model", api_key="k", url="")


class Judge:
    def __init__(self, verdict: str = "CONCLUDED") -> None:
        self.verdict, self.calls = verdict, []

    def __call__(self, text: str, rule: str) -> str:
        self.calls.append(text)
        return self.verdict


class Reasoner:
    def __init__(self) -> None:
        self.requests: list[str] = []

    def __call__(self, request: str) -> str:
        self.requests.append(request)
        return ""


def boot(data: Path, judge=None, reasoner=None, store=None, debounce=0.0):
    if store is not None:
        restore(data, store, conn.MIRRORED_FILES)
    conn.seed_live_record(data)
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    c = conn.boot_connector(persona, data, lambda *a: "stub reply", resolve=lambda m, r: ROUTE,
                            elle_judge=judge, elle_reasoner=reasoner, record_store=store,
                            elle_debounce_s=debounce)
    c.elle_worker.stop()  # the tests drive tick() themselves, unless one says otherwise
    return c


def write_turn(c, text: str) -> None:
    with c.lock:
        c.loop.katie.register_turn(stamp=c.loop.tempe.stamp(), channel_id=1, role="user",
                                   content=text, author_name="Darren", trigger="test")


def pass_after_quiet(c) -> bool:
    """tick twice, the second past the debounce window: what the thread does."""
    w = c.elle_worker
    now = time.monotonic()
    w.tick(now)
    return w.tick(now + w.debounce_s + 1)


def test_a_turn_written_to_the_record_is_derived_with_no_chat_call(tmp_path):
    judge = Judge()
    c = boot(tmp_path / "e", judge)
    write_turn(c, "I love prog rock")
    assert c.lessons() == []
    assert pass_after_quiet(c)
    assert [l["detail"] for l in c.lessons()] == ["Darren loves prog rock"]
    assert judge.calls == ["Darren loves prog rock"]


def test_the_thread_runs_the_pass_by_itself(tmp_path):
    c = boot(tmp_path / "e", Judge(), debounce=0.2)
    c.elle_worker.start()
    write_turn(c, "I prefer tea")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not c.lessons():
        time.sleep(0.05)
    c.elle_worker.stop()
    assert [l["detail"] for l in c.lessons()] == ["Darren prefers tea"]


def test_no_record_change_means_no_pass_and_no_model_call(tmp_path):
    judge, reasoner = Judge(), Reasoner()
    c = boot(tmp_path / "e", judge, reasoner)
    for _ in range(5):
        assert not pass_after_quiet(c)
    assert c.elle_worker.passes == 0 and judge.calls == [] and reasoner.requests == []
    # A turn with no candidate and no open question: a pass, still no model call.
    write_turn(c, "What a grey afternoon")
    assert pass_after_quiet(c)
    assert c.elle_worker.passes == 1 and judge.calls == [] and reasoner.requests == []


def test_a_burst_inside_the_debounce_window_is_one_pass(tmp_path):
    judge = Judge()
    c = boot(tmp_path / "e", judge, debounce=5.0)
    w, t0 = c.elle_worker, time.monotonic()
    for i, text in enumerate(["I love jazz", "I hate rain", "I like tea"]):
        write_turn(c, text)
        assert not w.tick(t0 + i)  # the record is still moving
    assert w.passes == 0
    assert w.tick(t0 + 2 + 6) and w.passes == 1
    assert not w.tick(t0 + 20) and w.passes == 1
    assert sorted(judge.calls) == ["Darren hates rain", "Darren likes tea", "Darren loves jazz"]


def test_a_restart_brings_back_the_log_the_marker_and_the_held_pile(tmp_path):
    store, judge = MemoryStoreStub(), Judge("GRAY")
    first = tmp_path / "boot-1" / "entity"
    c = boot(first, judge, Reasoner(), store)
    write_turn(c, "I love prog rock")
    assert pass_after_quiet(c)
    assert c.mirror.wait_idle(15) and c.mirror.last_error is None
    held, marker = c.loop.elle.held(), c.elle_worker.marker
    [question] = c.questions()["questions"]
    assert question["open"]
    shutil.rmtree(first.parent)  # the ephemeral disk is gone

    judge2 = Judge()
    c2 = boot(tmp_path / "boot-2" / "entity", judge2, Reasoner(), store)
    assert c2.loop.elle.held() == held  # the pile is intact, not re-judged
    assert c2.elle_worker.marker == marker
    assert (c2.loop.data_dir / STATE_FILE).is_file()
    pass_after_quiet(c2)  # nothing new of hers to scan: the judge is never asked again
    assert judge2.calls == []
    [again] = c2.questions()["questions"]
    assert again["open"] and again["question"] == question["question"]


def test_the_next_chat_turn_reports_what_the_background_pass_did(tmp_path):
    c = boot(tmp_path / "e", Judge("GRAY"), Reasoner())
    write_turn(c, "I love prog rock")
    assert pass_after_quiet(c)
    out = c.chat({"message": "Tell me about the weather?", "persona": "Frankenstein", "register": "book"})
    work = out["engines"]["elle_work"]
    assert set(work) == {"opened", "closed", "reasoned", "changed"}
    assert [q["question"] for q in work["opened"]] == ["Is it so: Darren loves prog rock?"]
    again = c.chat({"message": "And tomorrow?", "persona": "Frankenstein", "register": "book"})
    assert again["engines"]["elle_work"]["opened"] == []  # reported once


def test_a_fresh_boot_seeds_from_the_seed_dir_with_no_lessons_log(tmp_path):
    seed = ROOT / "seeds" / "frankenstein"
    assert not (seed / "elle-lessons.jsonl").exists()
    assert not set(conn.MIRROR_ONLY_FILES) & set(conn.SEED_FILES)  # the gate is the four record files
    data = tmp_path / "fresh"
    assert conn.seed_live_record(data, seed)
    assert not (data / "elle-lessons.jsonl").exists()
    c = boot(tmp_path / "fresh2")  # missing log at boot: an empty pile
    assert c.lessons() == [] and c.loop.elle.held() == []
    assert c.elle_worker.marker == len(c.loop.katie.entries())  # the seed is never scanned
