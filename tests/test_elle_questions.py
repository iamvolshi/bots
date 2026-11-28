"""ELLE's questions: a folder per open question, worked in sealed sections.

Real loop on tmp dirs. The judge and the reasoner are stubs (test doubles,
never a live model). Every folder goes in through KATIE's append path; a
change supersedes; the state is only ever the model's word.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop, curator, elle_questions as eq
from bot.engines.katie import QUESTION_PREFIX
from bot.persona import load_cartridge

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seeds" / "frankenstein"


def gray_judge(text: str, rule: str) -> str:
    return "GRAY"


def say(loop: EngineLoop, text: str) -> None:
    ctx = loop.run(user_text=text, channel_id=1, trigger="test", author_name="Darren")
    loop.record_reply(channel_id=1, reply="Noted.", ctx=ctx, author_name="Frankenstein")


def block(sid: str, state: str | None = None, **material: str) -> str:
    lines = [f"=== {sid} ==="]
    if state is not None:
        lines.append(f"STATE: {state}")
    for key, label in (("observations", "OBSERVATIONS"), ("concerns", "CONCERNS"),
                       ("scratch", "SCRATCH PAD"), ("ideas", "IDEAS")):
        if key in material:
            lines.append(f"{label}: {material[key]}")
    lines.append(f"=== END {sid} ===")
    return "\n".join(lines)


class Reasoner:
    """A stub model: answers with the blocks it is given, records each request."""

    def __init__(self, reply: str = "") -> None:
        self.reply = reply
        self.requests: list[str] = []

    def __call__(self, request: str) -> str:
        self.requests.append(request)
        return self.reply


def folders(loop: EngineLoop):
    return [e for e in loop.katie.entries() if e.subject.startswith(QUESTION_PREFIX)]


# -- opening -----------------------------------------------------------------------


def test_a_gray_candidate_is_a_held_question_never_a_lesson(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge)
    loop.boot()
    say(loop, "I love prog rock")
    assert "Darren loves prog rock" not in loop.elle.lessons()
    assert loop.elle.held() == [("Darren loves prog rock", "derived:preference")]
    [q] = eq.questions_in(loop.katie)
    assert q.question == "Is it so: Darren loves prog rock?"
    assert q.state is None  # no one has named a state: none
    assert q.closed is None and q.number == 1
    [f] = folders(loop)
    assert f.subject == "elle-question-1"
    assert loop.katie.kid_number(f.kid) is not None  # its own KID at birth
    assert (f.state, f.authority, f.author_name) == ("WILD", 5, "ELLE")


def test_a_concluded_candidate_is_a_lesson_and_opens_no_question(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=lambda t, r: "CONCLUDED")
    loop.boot()
    say(loop, "I love prog rock")
    assert "Darren loves prog rock" in loop.elle.lessons()
    assert folders(loop) == []


def test_rules_only_opens_no_question(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    say(loop, "I love prog rock")
    assert folders(loop) == []


def test_opening_is_idempotent_and_survives_a_restart(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge)
    loop.boot()
    say(loop, "I love prog rock")
    say(loop, "hello")
    assert len(folders(loop)) == 1
    again = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge)
    again.boot()
    assert again.elle.held() == [("Darren loves prog rock", "derived:preference")]
    say(again, "hello again")
    assert len(folders(again)) == 1
    assert again.katie.verify_chain()[0]


def test_a_book_is_never_questioned(tmp_path):
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    loop = EngineLoop(data_dir=data, elle_judge=gray_judge)
    loop.boot()
    ctx = loop.run(user_text="a female of another sex, as hideous as myself", channel_id=1, trigger="test")
    loop.record_reply(channel_id=1, reply="Noted.", ctx=ctx)
    assert folders(loop) == []  # the book's chapters raise no question


# -- the state is the model's word, from its own section ------------------------------


def test_the_state_is_the_one_the_model_set(tmp_path):
    reasoner = Reasoner(block("q1", "suspicion", observations="said twice", concerns="only one source",
                              scratch="ask about Rush", ideas="check the next turn"))
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge, elle_reasoner=reasoner)
    loop.boot()
    say(loop, "I love prog rock")
    [q] = eq.questions_in(loop.katie)
    assert q.state == "suspicion"
    assert q.material == {"observations": ["said twice"], "concerns": ["only one source"],
                          "scratch": ["ask about Rush"], "ideas": ["check the next turn"]}
    assert q.versions == 2  # opened, then worked: a new folder that supersedes
    old, new = folders(loop)
    assert new.supersedes == old.event_id


@pytest.mark.parametrize("state", eq.FLOW)
def test_every_state_in_the_flow_is_kept(tmp_path, state):
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge, elle_reasoner=Reasoner(block("q1", state)))
    loop.boot()
    say(loop, "I love prog rock")
    assert eq.questions_in(loop.katie)[0].state == state


def test_a_word_outside_the_flow_or_no_block_sets_no_state(tmp_path):
    for reply in (block("q1", "probably"), "", "STATE: opinion"):
        loop = EngineLoop(data_dir=tmp_path / f"e{len(reply)}", elle_judge=gray_judge, elle_reasoner=Reasoner(reply))
        loop.boot()
        say(loop, "I love prog rock")
        assert eq.questions_in(loop.katie)[0].state is None, reply


def test_a_failed_reasoning_call_changes_nothing(tmp_path):
    def broken(_request: str) -> str:
        raise RuntimeError("model down")

    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge, elle_reasoner=broken)
    loop.boot()
    say(loop, "I love prog rock")
    [q] = eq.questions_in(loop.katie)
    assert q.state is None and q.versions == 1


def test_sections_never_bleed_into_each_other(tmp_path):
    """Two questions, two angles, one call: each verdict stays in its own section."""
    reasoner = Reasoner("\n".join([
        block("q1", "opinion", observations="rock angle only"),
        block("q2", "rumor", concerns="jazz angle only"),
    ]))
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge, elle_reasoner=reasoner)
    loop.boot()
    say(loop, "I love prog rock")
    say(loop, "I hate jazz")
    q1, q2 = eq.questions_in(loop.katie)
    assert (q1.source, q1.state) == ("Darren loves prog rock", "opinion")
    assert (q2.source, q2.state) == ("Darren hates jazz", "rumor")
    assert q1.material["observations"] == ["rock angle only"] and q1.material["concerns"] == []
    assert q2.material["concerns"] == ["jazz angle only"] and q2.material["observations"] == []
    # The request sealed each question in its own section.
    request = reasoner.requests[-1]
    s1 = request.split("=== SECTION q1 ===")[1].split("=== END SECTION q1 ===")[0]
    s2 = request.split("=== SECTION q2 ===")[1].split("=== END SECTION q2 ===")[0]
    assert "prog rock" in s1 and "jazz" not in s1
    assert "jazz" in s2 and "prog rock" not in s2
    assert "rock angle only" in s1 and "rock angle only" not in s2


def test_read_sections_reads_only_its_own_block():
    reply = block("q1", "opinion", ideas="one") + "\nSTATE: answer\n" + block("q2", ideas="two")
    got = eq.read_sections(reply, ["q1", "q2", "q3"])
    assert got["q1"] == {"state": "opinion", "material": {"observations": [], "concerns": [], "scratch": [], "ideas": ["one"]}}
    assert got["q2"]["state"] is None and got["q2"]["material"]["ideas"] == ["two"]
    assert "q3" not in got


def test_an_answered_question_leaves_the_open_pile(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge, elle_reasoner=Reasoner(block("q1", "answer")))
    loop.boot()
    say(loop, "I love prog rock")
    [q] = eq.questions_in(loop.katie)
    assert (q.state, q.closed) == ("answer", "answered")
    assert eq.open_pile(loop.katie) == []


def test_a_superseded_question_leaves_the_pile_and_can_open_again(tmp_path):
    verdicts = {"Darren loves prog rock": "GRAY", "Darren hates prog rock": "CONCLUDED"}
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=lambda t, r: verdicts.get(t, "GRAY"))
    loop.boot()
    say(loop, "I love prog rock")
    assert len(eq.open_pile(loop.katie)) == 1
    say(loop, "I hate prog rock")  # a learned reversal supersedes the held one
    assert loop.elle.held() == []
    [q] = eq.questions_in(loop.katie)
    assert q.closed == "superseded"
    assert eq.open_pile(loop.katie) == []
    say(loop, "I love prog rock")  # said again: unknown again, judged again, held again
    assert [q.source for q in eq.open_pile(loop.katie)] == ["Darren loves prog rock"]
    assert eq.open_pile(loop.katie)[0].number == 2


def test_curator_never_files_a_question_folder(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge)
    loop.boot()
    say(loop, "I love prog rock")
    curator.file_record(loop.katie, loop.tempe)
    assert not any(s.startswith("curator-folder-elle-question") for s in {e.subject for e in loop.katie.entries()})


# -- the connector ---------------------------------------------------------------------


def test_get_questions_serves_the_folders_and_the_sectioned_request(tmp_path):
    reasoner = Reasoner(block("q1", "consideration", scratch="weigh it"))
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    c = conn.boot_connector(persona, tmp_path / "entity", lambda *a: "Noted.", resolve=lambda m, r: route,
                            elle_judge=gray_judge, elle_reasoner=reasoner)
    assert c.questions() == {"questions": [], "reasoning": None}
    c.chat({"message": "I love prog rock", "persona": "Frankenstein", "register": "book"})
    got = c.questions()
    [q] = got["questions"]
    assert q["question"] == "Is it so: Audit UI loves prog rock?"
    assert (q["state"], q["open"], q["versions"]) == ("consideration", True, 2)
    assert q["scratch"] == ["weigh it"] and q["observations"] == []
    assert q["subject"] == "elle-question-1" and isinstance(q["kid"], int)
    assert got["reasoning"] == reasoner.requests[-1]
    assert "=== SECTION q1 ===" in got["reasoning"]


# -- the turn report ------------------------------------------------------------


def test_question_work_is_reported_on_the_loop(tmp_path):
    loop = EngineLoop(data_dir=tmp_path / "e", elle_judge=gray_judge)
    loop.boot()
    say(loop, "hello there")
    assert loop.last_question_work == {"opened": [], "closed": [], "reasoned": 0, "changed": []}
    say(loop, "I love prog rock")
    assert loop.last_question_work == {
        "opened": [{"number": 1, "question": "Is it so: Darren loves prog rock?"}],
        "closed": [],
        "reasoned": 0,
        "changed": [],
    }


def test_chat_reports_elle_question_work_every_turn(tmp_path):
    reasoner = Reasoner(block("q1", "suspicion", observations="noted"))
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="<redacted>", url="")
    c = conn.boot_connector(persona, tmp_path / "entity", lambda *a: "Noted.", resolve=lambda m, r: route,
                            elle_judge=gray_judge, elle_reasoner=reasoner)
    turn = c.chat({"message": "I love prog rock", "persona": "Frankenstein", "register": "book"})
    work = turn["engines"]["elle_work"]
    assert work["opened"] == [{"number": 1, "question": "Is it so: Audit UI loves prog rock?"}]
    assert work["closed"] == []
    assert work["reasoned"] == 1
    assert work["changed"] == [
        {"number": 1, "question": "Is it so: Audit UI loves prog rock?", "state": "suspicion"}
    ]
    # The next turn opens nothing new, but ELLE still reasons over the pile:
    # the report stays present, so the turn still shows her working.
    turn2 = c.chat({"message": "and now?", "persona": "Frankenstein", "register": "book"})
    assert turn2["engines"]["elle_work"] == {
        "opened": [], "closed": [], "reasoned": 1, "changed": [],
    }
