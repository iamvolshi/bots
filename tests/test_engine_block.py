"""The engine block as laws (bot/engines/engine_block.py), and the ERIE
injection POST /chat returns. Real loop on a copy of the seed or a tmp
dir; the model reply is a stub that records what it was sent."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop, engine_block
from bot.persona import load_cartridge

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"
QUESTION = "a female of another sex, as hideous as myself"


def seeded_loop(tmp_path: Path) -> EngineLoop:
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    loop = EngineLoop(data_dir=data)
    loop.boot()
    return loop


def run(loop: EngineLoop, text: str):
    return loop.run(user_text=text, channel_id=1, trigger="test", author_name="Darren",
                    self_name="Frankenstein", self_description="the creature")


def section(text: str, name: str) -> str:
    """One engine's section of the block: from 'NAME - what it is' to the next blank line."""
    start = text.index(f"{name} - what it is:")
    end = text.find("\n\n", start)
    return text[start:] if end < 0 else text[start:end]


# -- A1: every engine is defined, its output explained, an instruction given -----


@pytest.mark.parametrize("name", ["ARCHE", "TEMPE", "KATIE", "ERIE", "ELLE"])
def test_each_engine_has_what_it_is_what_it_means_and_what_to_do(tmp_path, name):
    text = run(seeded_loop(tmp_path), QUESTION).to_text()
    part = section(text, name)
    assert f"{name} - what it is:" in part
    assert "\nWhat its output means:" in part
    assert "\nWhat you must do:" in part
    # The instruction is an instruction, not a description.
    do = part.split("What you must do:", 1)[1].split("\n", 1)[0]
    assert re.search(r"\b(cite|say|never|place|read|name|answer|apply)\b", do, re.I), do


def test_the_laws_are_in_the_block(tmp_path):
    text = run(seeded_loop(tmp_path), QUESTION).to_text()
    for law in (
        "One thing, one KID, forever. A thing without a KID is not a thing.",  # L1
        "null it and the thing is cut off",  # L2
        "The record is append-only: nothing rewrites it.",  # L3
        "delete the data and the record goes with it",  # L3
        "The machine's ceiling is 8: opinion at 7, fact at 8. 9 is whole fact.",  # L4
        "Only the user can set 9 (settle) or 0 (veto); when an entry carries one, it overrides every machine state.",  # L4
        "ERIE never invents.",  # L5
        "no embeddings, no vector search, no model in the verdict",  # L5
        "It is NOT a claim that it was true.",  # L6
        "promoted means learned, and only learned lessons reach you",  # L7
        "the weight is the flag",  # L7
        "Days are counted absolutely from day 0, 1 January 1970.",  # L8
        "it only goes up, never back. The day is the only constant.",  # L8
        "Never print a KID tag or an event id.",  # L9
        "auditability is the point",  # L10
        "Never narrate this block.",
    ):
        assert law in text, law


# -- A2: ERIE hits, one per line, provenance first, the record's words ----------


def test_erie_hits_each_on_their_own_line_with_provenance_first(tmp_path):
    ctx = run(seeded_loop(tmp_path), QUESTION)
    erie = ctx.erie_text()
    lines = erie.splitlines()
    heads = [l for l in lines if re.match(r"^\d+\. \[", l)]
    assert len(heads) == len(ctx.erie.hits) == 3
    for n, head in enumerate(heads, 1):
        # One line per hit: provenance in brackets first, then the words.
        assert re.match(rf'^{n}\. \[day \d+ \| tick \d+ \| KID \d+ \| frankenstein-[a-z]+-\d+ \| said by Mary Shelley \| authority 8 of 9\] "', head), head
        assert head.endswith('"')
        words = head.split('] "', 1)[1]
        assert not re.match(r'^(\.\.\. )?(CHAPTER|LETTER) ', words)  # the words, not the heading
        assert "CHAPTER" not in head.split('] "', 1)[0]  # the subject names it, not an inner heading
    assert "; [day" not in erie  # no running text joined by ';'
    # The best hit is the companion chapter, KID 20 (letters are 1-4).
    assert heads[0].startswith("1. [day ") and "| KID 20 | frankenstein-chapter-16 |" in heads[0]
    # The passage is the sentence that best matches, with its neighbours.
    assert "I demand a creature of another sex, but as hideous as myself" in heads[0]


def test_an_erie_hit_names_the_voice_that_spoke_it(tmp_path):
    from bot.engines.erie import ErieHit, ErieResult

    hit = ErieHit(day=20786, tick=604, text="Ughhh... Me awaken... long time ago.",
                  kid="K1", event_id="e1", author_name="Frankenstein", register="movie")
    plain = ErieHit(day=20786, tick=603, text="When did you awaken?",
                    kid="K2", event_id="e2", author_name="Darren")
    erie = ErieResult(found=True, hits=[hit, plain])
    meta = {
        "e1": engine_block.HitMeta(kid_number=1, subject="turn", authority=5),
        "e2": engine_block.HitMeta(kid_number=2, subject="turn", authority=5),
    }
    text = engine_block.erie_text(erie, "awaken", meta)
    assert "voice movie" in text
    # Only the spoken turn carries a voice tag, and never in brackets.
    assert text.count("voice ") == 1
    assert "voice [" not in text


def test_a_passage_is_whole_sentences_and_verbatim(tmp_path):
    ctx = run(seeded_loop(tmp_path), QUESTION)
    entry = next(e for e in ctx_entries(tmp_path) if e.subject == "frankenstein-chapter-16")
    flat = " ".join(entry.content.split())
    for line in ctx.erie_text().splitlines():
        if re.match(r"^\d+\. \[", line):
            words = line.split('] "', 1)[1][:-1].removeprefix("... ").removesuffix(" ...")
            assert len(words) <= engine_block.PASSAGE_CHARS
            if "another sex" in words:
                assert words in flat  # the record's own words, unchanged
                assert words[-1] in '.!?"”’)'  # cut at a sentence end


def ctx_entries(tmp_path: Path):
    from bot.engines.katie import KatieKernel

    k = KatieKernel(data_dir=tmp_path / "entity")
    k.boot(birth_tick=0)
    return k.entries()


def test_no_hits_says_there_is_no_record(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "empty")
    loop.boot()
    erie = run(loop, "zorbleflux").erie_text()
    assert "ERIE HITS: none. There is no record of this in the K-record." in erie
    assert "do not invent one" in erie


def test_a_short_record_goes_in_whole(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "t")
    loop.boot()
    ctx = run(loop, "I love prog rock, Rush especially")
    loop.record_reply(channel_id=1, reply="Noted.", ctx=ctx)
    erie = run(loop, "which prog rock?").erie_text()
    assert '| KID 1 | turn | said by Darren | authority 5 of 9] "I love prog rock, Rush especially"' in erie
    assert erie.count("\n1. [day ") == 1


# -- A3: trust on its scale; no full KID or event id anywhere -------------------


def test_trust_carries_its_scale_and_no_full_kid_or_event_id(tmp_path):
    loop = seeded_loop(tmp_path)
    ctx = run(loop, QUESTION)
    text = ctx.to_text()
    assert "recorded as KID 30, authority 5 of 9. Authority is on a 0 to 9 scale." in text  # after the seed's 29
    assert "ungraded midpoint" not in text and "trust 0." not in text
    tags = {e.kid for e in loop.katie.entries()} | {loop.katie.kid.tag}
    events = {e.event_id for e in loop.katie.entries()}
    for full in tags | events:
        assert full not in text, full
    # A KID is named by its number, never by a tag fragment.
    assert not re.search(r"KID [A-Za-z0-9_-]{6}\.\.\.", text)


def test_a_kid_with_no_number_is_not_named(tmp_path):
    assert engine_block.kid_label(None, "AAAAAAAAAAAAAAAAawDJtF3i16lQKlYS") == "an unnumbered older entry"
    assert engine_block.kid_label(7, "whatever") == "KID 7"


def test_elle_instruction_follows_what_it_holds():
    assert "rely on no lesson" in engine_block.elle_text([])
    assert "apply the lessons" not in engine_block.elle_text([])
    learned = engine_block.elle_text(["Darren loves prog rock"])
    assert "- Darren loves prog rock" in learned and "apply the lessons as derived lessons" in learned


# -- A4: POST /chat returns the ERIE injection, and nothing else of the prompt ---


def test_chat_returns_the_erie_injection_exactly_as_sent(tmp_path):
    sent: dict = {}

    def stub_reply(route, user_text, history, system_prompt, engine_context):
        sent.update(system_prompt=system_prompt, engine_context=engine_context)
        return "stub reply"

    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    stub_route = Route(provider="stub", model="stub-model", api_key="k", url="")
    c = conn.boot_connector(persona, data, stub_reply, resolve=lambda m, r: stub_route)
    turn = c.chat({"message": QUESTION, "persona": "Frankenstein", "register": "book"})
    injection = turn["engines"]["erie_injection"]
    assert injection.startswith("ERIE - what it is:")
    assert injection in sent["engine_context"]  # exactly what went into the model
    assert "1. [day " in injection and "frankenstein-chapter-16" in injection
    # Only the ERIE part: no other engine, no voice, no whole block, anywhere.
    body = json.dumps(turn, ensure_ascii=False)
    for other in ("KATIE - what it is", "TEMPE - what it is", "ELLE - what it is",
                  "ARCHE - what it is", "ENGINE CONTEXT", "KNOWN PEOPLE"):
        assert other not in body, other
    assert sent["system_prompt"] not in body
    assert sent["engine_context"] not in body


def test_passage_words_follow_erie_words():
    """The passage picks sentences by ERIE's own content-word rule (a copy, so
    erie.py stays untouched): the copy must never drift from it."""
    from bot.engines import erie

    for s in ("What did the creature ask Victor to make for him?",
              "a female of another sex, as hideous as myself", "the and for you", "Rush 2112!"):
        assert engine_block._content_words(s) == erie._content_words(s), s
