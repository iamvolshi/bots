"""Which persona voice spoke is stamped on the record, and the model sees it as a speaker tag.

The register key (movie, book, young-frankenstein) rides on the assistant
turn's record line. It is not a hash input, so records written before the
stamp still verify. The model sees the voice as the message's name on
history turns and in plain words on ERIE hits, so one voice does not echo
another's turns as its own; it never reaches the reply text, and never as
a KID or event id. Real loop and connector on tmp dirs; the model reply
is a stub (a test double).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop
from bot.engines.katie import KatieKernel, KatieRecord
from bot.engines.tempe import TempeSocket
from bot.persona import load_cartridge

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"
REGISTERS = ("movie", "book", "young-frankenstein")


def test_a_stamped_record_survives_the_line_round_trip(tmp_path):
    k = KatieKernel(data_dir=tmp_path / "k")
    k.boot(birth_tick=0)
    rec = k.register_turn(stamp=TempeSocket().stamp(), channel_id=1, role="assistant",
                          content="Fire bad.", author_name="Frankenstein", register="movie")
    line = rec.to_line()
    assert json.loads(line)["register"] == "movie"
    assert KatieRecord.from_line(line) == rec
    again = KatieKernel(data_dir=tmp_path / "k")
    again.boot(birth_tick=0)
    assert again.entries()[0].register == "movie"
    assert again.verify_chain() == (True, "1 entries, chain intact")


def test_an_old_line_with_no_register_loads_unstamped(tmp_path):
    k = KatieKernel(data_dir=tmp_path / "k")
    k.boot(birth_tick=0)
    k.register_turn(stamp=TempeSocket().stamp(), channel_id=1, role="user", content="hi")
    # Strip the key from the line, as a record written before the stamp has it.
    path = tmp_path / "k" / "k-record.jsonl"
    row = json.loads(path.read_text(encoding="utf-8"))
    del row["register"]
    path.write_text(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    old = KatieKernel(data_dir=tmp_path / "k")
    old.boot(birth_tick=0)  # verifies: the register is not a hash input
    assert old.entries()[0].register == ""
    assert old.verify_chain() == (True, "1 entries, chain intact")


def test_the_seed_written_before_the_stamp_still_loads_and_verifies(tmp_path):
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    lines = (data / "k-record.jsonl").read_text(encoding="utf-8").splitlines()
    # The novel's 27 were written before the stamp; the biographies after.
    assert all('"register"' not in line for line in lines[:27])
    loop = EngineLoop(data_dir=data)
    resume = loop.boot()
    assert resume.chain_detail == "29 entries, chain intact"
    assert {(e.state, e.authority, e.register) for e in loop.katie.entries()} == {("MATURE", 8, "")}


@pytest.fixture
def connector(tmp_path):
    sent: list[dict] = []

    def stub_reply(route, user_text, history, system_prompt, engine_context):
        sent.append({"history": history, "engine_context": engine_context})
        return f"stub reply to {user_text}"

    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    c = conn.boot_connector(persona, tmp_path / "entity", stub_reply, resolve=lambda m, r: route)
    return c, sent


def test_each_voice_stamps_its_reply_and_only_its_reply(connector):
    c, _sent = connector
    replies = {}
    for register in REGISTERS:
        turn = c.chat({"message": f"Introduce yourself ({register})", "persona": "Frankenstein", "register": register})
        replies[register] = turn["engines"]["arche"]["reply"]
    entries = c.entries()
    turns = [e for e in entries if e["subject"] == "turn"]
    assert len(turns) == 6
    by_reason = [(e["reason"], e["register"]) for e in turns]
    assert by_reason == [
        ("user turn (connector)", ""), ("assistant turn (reply)", "movie"),
        ("user turn (connector)", ""), ("assistant turn (reply)", "book"),
        ("user turn (connector)", ""), ("assistant turn (reply)", "young-frankenstein"),
    ]
    # The chat reads normally: the reply is the model's words, no name or register added.
    assert replies["movie"] == "stub reply to Introduce yourself (movie)"
    assert c.loop.katie.verify_chain()[0]


def test_the_voice_tag_reaches_the_model(connector):
    c, sent = connector
    c.chat({"message": "first", "persona": "Frankenstein", "register": "movie"})
    c.chat({"message": "second", "persona": "Frankenstein", "register": "book"})
    history = sent[-1]["history"]
    assert history
    # The first turn's assistant reply carries its voice; user turns carry none.
    spoken = [t for t in history if t["role"] == "assistant"]
    assert spoken and all(t["register"] == "movie" for t in spoken)
    assert all(t["register"] == "" for t in history if t["role"] == "user")
    # The tag is a speaker tag only: no KID or event id rides the history.
    assert "kid" not in json.dumps(history) and "event_id" not in json.dumps(history)


def test_an_erie_hit_names_the_voice_that_spoke_it(connector):
    c, sent = connector
    c.chat({"message": "hello world fire", "persona": "Frankenstein", "register": "movie"})
    c.chat({"message": "hello world fire again", "persona": "Frankenstein", "register": "book"})
    context = sent[-1]["engine_context"]
    # The first turn is retrieved for the second question, and the hit names Movie's voice.
    assert "voice movie" in context
    # The reply itself carries no voice tag: the chat reads normally.
    assert c.loop.katie.verify_chain()[0]
