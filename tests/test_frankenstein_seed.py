"""The 1818 Frankenstein seed (seeds/frankenstein/) and how ERIE reads it."""
from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.engines import EngineLoop
from bot.engines.katie import KatieKernel

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"

_spec = importlib.util.spec_from_file_location(
    "ingest_frankenstein", ROOT / "scripts" / "ingest_frankenstein.py"
)
ingest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ingest)

ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX"]
# The novel's own headings, in order: letters, then chapters per volume.
HEADINGS = (
    [f"LETTER {r}." for r in ROMAN[:4]]
    + [f"CHAPTER {r}." for count in (7, 9, 7) for r in ROMAN[:count]]
)
SUBJECTS = (
    [f"frankenstein-letter-{n}" for n in range(1, 5)]
    + [f"frankenstein-chapter-{n}" for n in range(1, 24)]
)


def seed_copy(tmp_path: Path) -> Path:
    work = tmp_path / "seed"
    shutil.copytree(SEED, work, dirs_exist_ok=True)
    return work


def seed_entries(tmp_path: Path):
    katie = KatieKernel(data_dir=seed_copy(tmp_path))
    katie.boot(birth_tick=0)
    return katie


# -- chunking (the committed seed) ------------------------------------------


def test_seed_holds_27_chunks_in_novel_order(tmp_path):
    every = seed_entries(tmp_path).entries()
    # The novel's 27, then the two persona biographies (test_biographies.py).
    assert len(every) == 29
    entries = every[:27]
    assert [e.subject for e in entries] == SUBJECTS
    for entry, heading in zip(entries, HEADINGS):
        assert entry.content.startswith(heading + "\n")
        assert entry.content.strip() != heading  # never empty
        assert entry.author_name == "Mary Shelley"
        assert entry.reason == "ingest: frankenstein novel, Gutenberg 41445"
        assert entry.state == "MATURE" and entry.authority == 8  # a book: known, not wild
        assert entry.role == "" and entry.channel_id == 0
    assert entries[0].evidence == ["Project Gutenberg 41445, Letter 1"]
    assert entries[-1].evidence == ["Project Gutenberg 41445, Chapter 23"]
    assert entries[-1].content.rstrip().endswith("THE END.")


def test_seed_holds_no_gutenberg_text_or_volume_matter(tmp_path):
    for entry in seed_entries(tmp_path).entries()[:27]:
        text = entry.content
        for banned in ("Project Gutenberg", "PROJECT GUTENBERG", "Gutenberg-tm",
                       "*** START", "*** END", "END OF VOL.", "VOL. II.",
                       "VOL. III.", "LACKINGTON", "IN THREE VOLUMES",
                       "Did I request thee, Maker",
                       "FRANKENSTEIN;", "THE MODERN PROMETHEUS"):
            assert banned not in text, (entry.subject, banned)


def test_seed_is_minted_not_backdated(tmp_path):
    for entry in seed_entries(tmp_path).entries():
        assert entry.tek_t > 1_700_000_000  # mint time, not 1818
    ticks = [e.tick for e in seed_entries(tmp_path / "again").entries()]
    assert ticks == sorted(ticks) and len(set(ticks)) == 29
    assert json.loads((SEED / "tempe-state.json").read_text())["tick"] > ticks[-1]


# -- the split itself (a stub text, no network) ------------------------------


def stub_novel(chapters=(7, 9, 7)) -> str:
    parts = ["*** START OF THE PROJECT GUTENBERG EBOOK 41445 ***\n",
             "FRANKENSTEIN;\n\nOR,\n\nTHE MODERN PROMETHEUS.\n\nPREFACE.\n\nfront.\n"]
    for r in ROMAN[:4]:
        parts.append(f"\n\n\n\nLETTER {r}.\n\n\nletter {r} text.\n")
    parts.append("\n\n\n\nFRANKENSTEIN;\n\nOR,\n\nTHE MODERN PROMETHEUS.\n")
    for vol, count in enumerate(chapters, 1):
        if vol > 1:
            parts.append(f"\n\nEND OF VOL. {ROMAN[vol - 2]}.\n\n\n\n\nFRANKENSTEIN;\n\n"
                         f"    VOL. {ROMAN[vol - 1]}.\n\n    Paradise Lost.\n")
        for r in ROMAN[:count]:
            parts.append(f"\n\n\n\nCHAPTER {r}.\n\n\nvol {vol} chapter {r} text.\n")
    parts.append("\n\nTHE END.\n\n*** END OF THE PROJECT GUTENBERG EBOOK 41445 ***\nlicense\n")
    return "".join(parts)


def test_split_trims_title_pages_and_numbers_straight_through():
    text = stub_novel()
    ingest.check_header(text)
    chunks = ingest.split_novel(ingest.strip_gutenberg(text))
    assert [c["subject"] for c in chunks] == SUBJECTS
    assert chunks[3]["content"] == "LETTER IV.\n\n\nletter IV text."
    assert chunks[10]["content"] == "CHAPTER VII.\n\n\nvol 1 chapter VII text."
    assert chunks[11]["content"] == "CHAPTER I.\n\n\nvol 2 chapter I text."
    assert chunks[-1]["content"].endswith("THE END.")
    assert all("license" not in c["content"] for c in chunks)


def test_split_refuses_any_other_count():
    with pytest.raises(ingest.IngestError, match="expected 27"):
        ingest.split_novel(ingest.strip_gutenberg(stub_novel((7, 9, 8))))
    with pytest.raises(ingest.IngestError):  # 1831's chapter run, same total
        ingest.split_novel(ingest.strip_gutenberg(stub_novel((8, 9, 6))))


def test_header_must_name_ebook_41445():
    with pytest.raises(ingest.IngestError, match="41445"):
        ingest.check_header(stub_novel().replace("41445", "84"))


def test_ingest_appends_through_the_kernel_and_verifies(tmp_path):
    chunks = ingest.split_novel(ingest.strip_gutenberg(stub_novel()))
    kid = ingest.ingest(chunks, tmp_path)
    fresh = KatieKernel(data_dir=tmp_path)
    assert fresh.boot(birth_tick=0).tag == kid
    assert fresh.verify_chain() == (True, "27 entries, chain intact")
    with pytest.raises(ingest.IngestError, match="already holds"):
        ingest.ingest(chunks, tmp_path)


# -- chain ---------------------------------------------------------------------


def test_fresh_boot_on_the_seed_verifies(tmp_path):
    loop = EngineLoop(data_dir=seed_copy(tmp_path))
    resume = loop.boot()
    assert resume.chain_ok and resume.chain_detail == "29 entries, chain intact"
    assert resume.turns_total == 0  # source records are not turns
    assert loop.katie.turns() == [] and len(loop.katie.sources()) == 29


# -- ERIE ------------------------------------------------------------------------


def test_erie_retrieves_the_companion_chapter(tmp_path):
    loop = EngineLoop(data_dir=seed_copy(tmp_path))
    loop.boot()
    # The creature's demand, Vol. II Chapter IX: words found together
    # in that chapter only.
    hit = loop.erie.retrieve(
        pool=loop._pool(), query="a female of another sex, as hideous as myself"
    ).hits[0]
    entry = next(e for e in loop.katie.entries() if e.event_id == hit.event_id)
    assert entry.subject == "frankenstein-chapter-16"
    assert "You must create a female for me" in hit.text
    assert hit.author_name == "Mary Shelley"


def test_erie_still_retrieves_turns(tmp_path):
    loop = EngineLoop(data_dir=seed_copy(tmp_path))
    loop.boot()
    ctx = loop.run(user_text="my zorbleflux is purple", channel_id=7, trigger="test")
    loop.record_reply(channel_id=7, reply="noted", ctx=ctx)
    hits = loop.erie.retrieve(pool=loop._pool(), query="zorbleflux").hits
    assert [h.text for h in hits] == ["my zorbleflux is purple"]
    # Turn history and ELLE's history stay turns only.
    assert [t.content for t in loop.katie.turns(7)] == ["my zorbleflux is purple", "noted"]
    assert all(t["content"] != "" for t in loop.resume_turns(7))
    assert len(loop.resume_turns(7)) == 2


def test_pool_channel_filter_keeps_sources(tmp_path):
    loop = EngineLoop(data_dir=seed_copy(tmp_path))
    loop.boot()
    ctx = loop.run(user_text="hello there", channel_id=7, trigger="test")
    assert len(loop._pool(8)) == 27  # other channel: the novel only (no register, no biography)
    assert len(loop._pool(7)) == 28
    assert ctx.record.tick == 29  # TEMPE carries on after the seed


# -- connector boot --------------------------------------------------------------


def test_connector_boot_copies_the_seed_into_an_empty_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PORT", "not-a-port")  # stop main after boot, before serving
    monkeypatch.setattr(conn, "load_dotenv", lambda _p: None)
    assert conn.main([]) == 2
    assert "k-record seeded from" in capsys.readouterr().out
    live = KatieKernel(data_dir=tmp_path / "entity")
    live.boot(birth_tick=0)
    assert len(live.sources()) == 29
    # Curator filed the seeded record at boot: one folder per seed entry.
    assert len(live.entries()) == 29 + 29
    assert all(e.subject.startswith("curator-folder-frankenstein-") for e in live.entries()[29:])
    assert live.kid.tag == json.loads((SEED / "katie-state.json").read_text())["kid_tag"]


def test_seed_never_overwrites_a_live_record(tmp_path):
    live = tmp_path / "entity"
    live.mkdir()
    (live / "k-record.jsonl").write_text("", encoding="utf-8")
    assert conn.seed_live_record(live) is False
    assert (live / "k-record.jsonl").read_text(encoding="utf-8") == ""


def test_partial_seed_copies_nothing(tmp_path):
    seed = seed_copy(tmp_path)
    (seed / "tempe-state.json").unlink()
    live = tmp_path / "entity"
    assert conn.seed_live_record(live, seed) is False
    assert not live.exists()
