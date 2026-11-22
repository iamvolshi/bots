"""Persona biographies (Darren, Nov 22): the two Wikipedia entries live in
the record, and ERIE serves each voice only its own.

Real kernel and loop on copies of the seed; the page tests use small
fixtures (never a live fetch of Wikipedia).
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop
from bot.engines.katie import SUBJECT_REGRADE, KatieKernel
from bot.engines.tempe import TempeSocket
from bot.persona import load_cartridge

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"
MOVIE = "frankenstein-biography-movie"
YF = "frankenstein-biography-young-frankenstein"

_spec = importlib.util.spec_from_file_location("ingest_biographies", ROOT / "scripts" / "ingest_biographies.py")
bios = importlib.util.module_from_spec(_spec)
sys.modules["ingest_biographies"] = bios  # dataclasses look their module up
_spec.loader.exec_module(bios)


def seeded_loop(tmp_path: Path) -> EngineLoop:
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    loop = EngineLoop(data_dir=data)
    loop.boot()
    return loop


def subjects_in(pool: list[dict], loop: EngineLoop) -> set[str]:
    by_id = {e.event_id: e.subject for e in loop.katie.entries()}
    return {by_id[p["event_id"]] for p in pool}


# -- the seed -------------------------------------------------------------------------


def test_the_seed_holds_the_novel_then_the_two_biographies(tmp_path):
    loop = seeded_loop(tmp_path)
    entries = loop.katie.entries()
    assert len(entries) == 29
    assert entries[26].subject == "frankenstein-chapter-23"
    movie, yf = entries[27], entries[28]
    assert (movie.subject, yf.subject) == (MOVIE, YF)
    for e, url in ((movie, "https://en.wikipedia.org/wiki/Frankenstein_(1931)"),
                   (yf, "https://en.wikipedia.org/wiki/Young_Frankenstein")):
        assert (e.state, e.authority, e.author_name) == ("MATURE", 8, "Wikipedia")
        assert e.evidence == [url]
    assert [loop.katie.kid_number(e.kid) for e in (movie, yf)] == [28, 29]
    assert movie.reason == "ingest: frankenstein 1931 film biography, Wikipedia"
    assert yf.reason == "ingest: young frankenstein 1974 biography, Wikipedia"
    assert movie.content.startswith("Frankenstein is a 1931 American")
    assert "Boris Karloff" in movie.content
    assert yf.content.startswith("Young Frankenstein is a 1974 American")
    assert "Peter Boyle" in yf.content
    assert loop.katie.verify_chain() == (True, "29 entries, chain intact")


def test_the_promote_pass_leaves_the_biographies_alone(tmp_path):
    loop = seeded_loop(tmp_path)
    loop.run(user_text="hello", channel_id=1, trigger="test")
    assert [e for e in loop.katie.entries() if e.subject == SUBJECT_REGRADE] == []


# -- the pool: each voice its own biography ------------------------------------------


def test_each_register_reads_only_its_own_biography(tmp_path):
    loop = seeded_loop(tmp_path)
    movie = subjects_in(loop._pool(register="movie"), loop)
    yf = subjects_in(loop._pool(register="young-frankenstein"), loop)
    book = subjects_in(loop._pool(register="book"), loop)
    none = subjects_in(loop._pool(), loop)
    assert MOVIE in movie and YF not in movie
    assert YF in yf and MOVIE not in yf
    assert MOVIE not in book and YF not in book  # the novel is Book's biography
    assert MOVIE not in none and YF not in none  # no register (Discord): today's pool
    for s in (movie, yf, book, none):
        assert "frankenstein-chapter-16" in s  # the novel rides every pool
    assert len(none) == 27


@pytest.mark.parametrize("register, own, other", [("movie", MOVIE, YF), ("young-frankenstein", YF, MOVIE)])
def test_a_self_question_finds_the_asking_voices_biography(tmp_path, register, own, other):
    # ERIE matches words as written: both entries say "portrayed" ("the
    # monster, is portrayed by Boris Karloff"; "Peter Boyle portrayed the
    # monster"), so the question uses that word.
    loop = seeded_loop(tmp_path)
    ctx = loop.run(user_text="who portrayed the monster?", channel_id=1, trigger="test", register=register)
    hit_subjects = [next(e.subject for e in loop.katie.entries() if e.event_id == h.event_id) for h in ctx.erie.hits]
    assert own in hit_subjects and other not in hit_subjects
    assert ("KID 28" if register == "movie" else "KID 29") in ctx.erie_text()


def test_the_connector_threads_the_register_to_erie(tmp_path):
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    c = conn.boot_connector(persona, data, lambda *a: "stub", resolve=lambda m, r: route)
    movie = c.chat({"message": "who portrayed the monster?", "persona": "Frankenstein", "register": "movie"})
    yf = c.chat({"message": "who portrayed the monster?", "persona": "Frankenstein", "register": "young-frankenstein"})
    assert "frankenstein-biography-movie" in movie["engines"]["erie_injection"]
    assert "frankenstein-biography-young-frankenstein" not in movie["engines"]["erie_injection"]
    assert "frankenstein-biography-young-frankenstein" in yf["engines"]["erie_injection"]
    assert "frankenstein-biography-movie" not in yf["engines"]["erie_injection"]


# -- the ingest script (fixtures, no network) -----------------------------------------

PAGE = '<html><h1 id="firstHeading" class="firstHeading"><span>{title}</span></h1></html>'


def test_check_page_needs_the_films_heading_and_first_sentence():
    movie = bios.BIOGRAPHIES[0]
    bios.check_page(movie, PAGE.format(title="Frankenstein (1931 film)"),
                    "Frankenstein is a 1931 American pre-Code horror film.\nMore.")
    with pytest.raises(bios.IngestError, match="first heading"):
        bios.check_page(movie, PAGE.format(title="Frankenstein (1910 film)"), "Frankenstein is a 1931 American film.")
    with pytest.raises(bios.IngestError, match="first sentence"):
        bios.check_page(movie, PAGE.format(title="Frankenstein (1931 film)"), "Frankenstein is a 1910 silent film.")


def novel_seed(tmp_path: Path) -> Path:
    """A 27-entry novel-only seed, built through the append path (a test double)."""
    seed = tmp_path / "novel"
    tempe = TempeSocket(state_path=seed / "tempe-state.json")
    k = KatieKernel(data_dir=seed)
    k.boot(birth_tick=tempe.tick)
    for n in range(27):
        k.register_source(stamp=tempe.stamp(), subject=f"frankenstein-chapter-{n + 1}", content=f"CHAPTER {n + 1}.\n\ntext",
                          author_name="Mary Shelley", reason="r", evidence=["e"])
    return seed


def test_append_keeps_the_novel_and_adds_kids_28_and_29(tmp_path):
    seed = novel_seed(tmp_path)
    before = (seed / "k-record.jsonl").read_text(encoding="utf-8").splitlines()
    out = tmp_path / "out"
    numbers = bios.append_biographies(seed, {"movie": "Frankenstein is a 1931 American film.",
                                             "young-frankenstein": "Young Frankenstein is a 1974 American film."}, out)
    assert numbers == [28, 29]
    after = (out / "k-record.jsonl").read_text(encoding="utf-8").splitlines()
    assert after[:27] == before  # never rebuilt: the novel's lines, byte for byte
    assert [json.loads(l)["subject"] for l in after[27:]] == [MOVIE, YF]
    assert json.loads(after[27])["content"] == "Frankenstein is a 1931 American film."
    # The seed it read is untouched; the result boots and verifies.
    assert (seed / "k-record.jsonl").read_text(encoding="utf-8").splitlines() == before
    k = KatieKernel(data_dir=out)
    k.boot(birth_tick=0)
    assert k.verify_chain() == (True, "29 entries, chain intact")


def test_append_refuses_a_seed_that_already_has_them(tmp_path):
    with pytest.raises(bios.IngestError, match="already holds a biography"):
        bios.append_biographies(SEED, {"movie": "x", "young-frankenstein": "y"}, tmp_path / "out")
    assert not (tmp_path / "out").exists()
