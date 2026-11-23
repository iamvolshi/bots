"""Curator files the user's subjects, by the transcript case crawler method.

Real kernel and connector on tmp dirs; the model reply is a stub and the judge's
transport is a stub (test doubles). Every folder goes in through KATIE's
append path, born with its own KID; a change is a new folder that
supersedes the old one. Darren's scope: the user's life only.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop, curator
from bot.engines.curator_cases import EXPLICIT, FACT, GREY, case_file, find_cases, name_subject
from bot.engines.curator_judge import SystemOneJudge, judge_from_env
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


def empty_loop(tmp_path: Path) -> EngineLoop:
    loop = EngineLoop(data_dir=tmp_path / "e")
    loop.boot()
    return loop


def say(loop: EngineLoop, text: str, role: str = "user"):
    return loop.katie.register_turn(stamp=loop.tempe.stamp(), channel_id=1, role=role, content=text)


def folders(katie: KatieKernel):
    return [e for e in katie.entries() if e.subject.startswith(FOLDER_PREFIX)]


def newest(katie: KatieKernel, subject: str):
    return curator.latest_folders(katie)[subject]


# -- the dog (Darren's worked example) --------------------------------------------


def test_a_question_about_the_dog_files_a_dog_folder(tmp_path):
    loop = seeded_loop(tmp_path)
    t = say(loop, "Tell me about Frankenstein's dog?")
    report = curator.file_record(loop.katie, loop.tempe)
    assert [(f.subject, f.action, f.status, f.shade) for f in report] == [("dog", "filed", EXPLICIT, 1)]
    dog = newest(loop.katie, "dog")
    assert dog.subject == "curator-folder-dog"
    assert (dog.state, dog.authority, dog.author_name) == ("WILD", 5, "Curator")
    kid = loop.katie.kid_number(t.kid)
    lines = dog.content.splitlines()
    assert lines[:4] == ["# dog", "- Status: EXPLICIT", "- Shade: 1 of 9", "- State: open"]
    entry = next(l for l in lines if "asked about" in l)
    assert entry.endswith(f": curious, asked about Frankenstein's dog (turn KID {kid}, {t.event_id})")
    assert f"- {entry[2:12]}: question asked (turn KID {kid})" in lines
    # Following entries: an opinion joins the same folder and darkens it.
    say(loop, "I like dogs")
    again = curator.file_record(loop.katie, loop.tempe)
    assert [(f.subject, f.action, f.shade) for f in again] == [("dog", "refiled", 2)]
    assert "opinion on dogs" in newest(loop.katie, "dog").content


def test_the_corpus_mentioning_a_dog_on_its_own_files_nothing(tmp_path):
    loop = empty_loop(tmp_path)
    for n in range(3):
        loop.katie.register_source(
            stamp=loop.tempe.stamp(), subject=f"frankenstein-chapter-{90 + n}",
            content="Tell me about the dog. The dog ran. I love dogs. The dog, the dog.",
            author_name="Mary Shelley", reason="test source", evidence=["test"])
    say(loop, "The reply mentions the dog, the dog, the dog.", role="assistant")
    assert curator.file_record(loop.katie, loop.tempe) == []
    assert folders(loop.katie) == []


# -- scope: the corpus is never a subject -----------------------------------------------


def test_an_ingested_subject_never_files_a_folder(tmp_path):
    loop = seeded_loop(tmp_path)
    assert curator.file_record(loop.katie, loop.tempe) == []
    assert folders(loop.katie) == []
    assert len(loop.katie.entries()) == 29  # the seed and nothing else


def test_a_corpus_topic_becomes_a_subject_when_the_user_brings_it_up(tmp_path):
    loop = seeded_loop(tmp_path)
    say(loop, "What about Elizabeth?")
    [f] = curator.file_record(loop.katie, loop.tempe)
    assert (f.subject, f.status) == ("elizabeth", EXPLICIT)


# -- standing: EXPLICIT and GREY ------------------------------------------------


def test_user_declared_is_explicit_and_machine_inferred_is_grey(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "Let's talk about the garden")
    say(loop, "The greenhouse needs water")
    say(loop, "Planted roses near the greenhouse today")
    cases = {c.subject: c for c in find_cases(loop.katie)}
    assert cases["garden"].status == EXPLICIT
    assert cases["greenhouse"].status == GREY
    assert "- Inferred: not judged (no judge configured)" in case_file(cases["greenhouse"])
    # A GREY case the user later names turns EXPLICIT.
    say(loop, "Tell me about my greenhouse")
    assert {c.subject: c for c in find_cases(loop.katie)}["greenhouse"].status == EXPLICIT


def test_shade_darkens_by_one_per_independent_support_and_is_black_by_the_eighth(tmp_path):
    loop = empty_loop(tmp_path)
    shades = []
    for n in range(10):
        say(loop, f"The greenhouse again, day {n}")
        say(loop, f"The greenhouse again, day {n}")  # the same words again: not independent
        got = {c.subject: c for c in find_cases(loop.katie)}.get("greenhouse")
        shades.append(got.shade if got else 0)
    # One mention is no flow yet; the opening instance is 1, then one per support.
    assert shades == [0, 2, 3, 4, 5, 6, 7, 8, 9, 9]
    case = {c.subject: c for c in find_cases(loop.katie)}["greenhouse"]
    assert case.supports == 9 and case.shade == 9
    # The 8-9 band: an inferred case is fact, by counting alone.
    assert case.status == FACT
    seven = empty_loop(tmp_path / "seven")
    for n in range(7):
        say(seven, f"The greenhouse, note {n}")
    assert {c.subject: c for c in find_cases(seven.katie)}["greenhouse"].status == GREY


def test_one_turn_can_feed_several_cases(tmp_path):
    loop = empty_loop(tmp_path)
    t = say(loop, "I love dogs and tell me about the castle")
    report = curator.file_record(loop.katie, loop.tempe)
    assert sorted(f.subject for f in report) == ["castle", "dog"]
    for subject in ("castle", "dog"):
        assert t.event_id in newest(loop.katie, subject).content


def test_a_one_off_remark_is_not_a_case(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "I had toast this morning.")
    say(loop, "Hello there")
    assert curator.file_record(loop.katie, loop.tempe) == []


def test_name_subject():
    assert name_subject("Frankenstein's dog") == ("dog", "Frankenstein's dog")
    assert name_subject("the old mills") == ("old-mill", "the old mills")
    assert name_subject("yourself") is None
    assert name_subject("it") is None


# -- filing --------------------------------------------------------------------------


def test_filing_is_idempotent_and_a_change_supersedes(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "Tell me about the castle")
    curator.file_record(loop.katie, loop.tempe)
    assert {f.action for f in curator.file_record(loop.katie, loop.tempe)} == {"skipped"}
    old = folders(loop.katie)[0]
    old_line = old.to_line()
    say(loop, "What about the castle tower?")
    say(loop, "And about the castle")
    report = curator.file_record(loop.katie, loop.tempe)
    assert ("castle", "refiled") in [(f.subject, f.action) for f in report]
    new = newest(loop.katie, "castle")
    assert folders(loop.katie)[0].to_line() == old_line  # never edited
    assert new.supersedes == old.event_id
    assert new.reason == "Curator re-filed folder for castle: its case file changed"
    assert loop.katie.kid_number(new.kid) != loop.katie.kid_number(old.kid)
    again = KatieKernel(data_dir=tmp_path / "e")
    again.boot(birth_tick=0)
    assert again.verify_chain()[0]


def test_bookkeeping_and_question_folders_are_never_filed(tmp_path):
    loop = empty_loop(tmp_path)
    t = say(loop, "hi")
    loop.katie.regrade(stamp=loop.tempe.stamp(), event_id=t.event_id, authority=7, reason="r")
    loop.exit_append("test")
    assert curator.file_record(loop.katie, loop.tempe) == []


def test_folders_stay_out_of_the_persona_pool(tmp_path):
    loop = seeded_loop(tmp_path)
    say(loop, "Tell me about the dog")
    curator.file_record(loop.katie, loop.tempe)
    pool_ids = {p["event_id"] for p in loop._pool()}
    assert folders(loop.katie)
    assert not pool_ids & {f.event_id for f in folders(loop.katie)}


# -- the judge: CLM-8B, in tiers ----------------------------------------------------------


CLM = "http://127.0.0.1:8700"


class SystemOneStub:
    """A System One transport double: answers by question type, logs each ask."""

    def __init__(self, cases=None, best=None, yes=None, fail=False):
        self.calls, self.cases, self.best, self.yes, self.fail = [], cases or {}, best or {}, yes or {}, fail

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, body))
        if self.fail:
            raise OSError("stub: down")
        answers = {}
        for qid, q in body["questions"].items():
            if q["type"] == "score":
                answers[qid] = {"type": "score", "score": 1.5}
            elif q["type"] == "choice":
                table = self.cases if qid == "cases" else self.best
                probs = {k: table.get(k, 0.0) for k in q["criteria"]}
                answers[qid] = {"type": "choice", "choice": max(probs, key=probs.get), "probabilities": probs}
            else:
                word = q["instructions"].split("'")[1]
                answers[qid] = {"type": "noul", "noul": self.yes.get(word, 0.0)}
        return {"model": "clm-stub", "answers": answers}


def grey_talk(loop):
    say(loop, "The greenhouse is warm and the weather is odd")
    say(loop, "More weather talk, and the greenhouse roof leaks, sadly")
    say(loop, "Sadly the greenhouse door sticks")


def test_ambiguity_goes_to_clm_in_three_tiers(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    stub = SystemOneStub(cases={"greenhouse": 0.6, "weather": 0.25, "sadly": 0.05, "none": 0.1},
                   best={"greenhouse": 0.7, "weather": 0.3}, yes={"greenhouse": 0.9})
    judge = SystemOneJudge(CLM, api_key="k", transport=stub)
    cases = find_cases(loop.katie, judge)
    assert [c.subject for c in cases] == ["greenhouse"]
    assert cases[0].judged == "judged by CLM-8B" and cases[0].status == GREY
    t1, t2, t3 = (c[2]["questions"] for c in stub.calls)
    assert {q["type"] for q in t1.values()} == {"choice", "score"}  # a percentage on each, in one pass
    assert set(t1["cases"]["criteria"]) == {"greenhouse", "weather", "sadly", "none"}
    assert set(t2["best"]["criteria"]) == {"greenhouse", "weather", "none"}  # narrowed: "sadly" fell out
    assert [q["type"] for q in t3.values()] == ["noul"]  # weather is under half of the best: only one asked
    url, headers, body = stub.calls[0]
    assert url == "http://127.0.0.1:8700/v1/systemone"
    assert headers["Authorization"] == "Bearer k" and body["model"] == "clm-latest"
    assert "- The greenhouse is warm" in body["state"]
    find_cases(loop.katie, judge)
    assert len(stub.calls) == 3  # the same findings are not asked twice


def test_clm_can_keep_the_top_two_and_say_no(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    stub = SystemOneStub(cases={"greenhouse": 0.5, "weather": 0.4}, best={"greenhouse": 0.55, "weather": 0.45},
                   yes={"greenhouse": 0.2, "weather": 0.8})
    cases = find_cases(loop.katie, SystemOneJudge(CLM, api_key="k", transport=stub))
    assert [c.subject for c in cases] == ["weather"]
    assert len(stub.calls[2][2]["questions"]) == 2  # the top two reached the yes/no tier


def test_a_failed_judge_never_drops_a_case(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    cases = find_cases(loop.katie, SystemOneJudge(CLM, api_key="k", transport=SystemOneStub(fail=True)))
    assert {c.subject for c in cases} == {"greenhouse", "weather", "sadly"}
    assert all(c.status == GREY and c.judged == "not judged (CLM-8B failed: OSError)" for c in cases)


def test_a_named_subject_never_waits_on_the_judge(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "Tell me about Frankenstein's dog?")
    stub = SystemOneStub()
    assert [c.subject for c in find_cases(loop.katie, SystemOneJudge(CLM, api_key="k", transport=stub))] == ["dog"]
    assert stub.calls == []


def test_judge_from_env():
    assert judge_from_env({}) is None
    assert judge_from_env({"TYPESAFE_API_KEY": "k"}) is None  # Jev was cancelled Nov 23
    clm = judge_from_env({"CLM_BASE_URL": "https://clm.example/", "CLM_API_KEY": "k"})
    assert (clm.url, clm.api_key, clm.model, clm.name) == ("https://clm.example/v1/systemone", "k", "clm-latest", "CLM-8B")
    local = judge_from_env({"CLM_BASE_URL": "http://127.0.0.1:8700/v1/systemone"})
    assert (local.url, local.api_key) == ("http://127.0.0.1:8700/v1/systemone", None)


# -- the connector ------------------------------------------------------------------


@pytest.fixture
def served(tmp_path):
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    return conn.boot_connector(persona, data, lambda *a: "stub reply", resolve=lambda m, r: route)


def test_a_fresh_boot_is_the_seed_and_no_folder(served):
    entries = served.entries()
    assert len(entries) == 29
    assert [e["kid"] for e in entries] == list(range(1, 30))
    assert not any(e["subject"].startswith(FOLDER_PREFIX) for e in entries)


def test_a_chat_turn_about_the_dog_files_the_dog_end_to_end(served):
    turn = served.chat({"message": "Tell me about Frankenstein's dog?", "persona": "Frankenstein",
                        "register": "book"})
    assert turn["engines"]["arche"]["reply"] == "stub reply"
    made = [e for e in served.entries() if e["subject"].startswith(FOLDER_PREFIX)]
    assert [e["subject"] for e in made] == ["curator-folder-dog"]
    report = served.curator_file()
    assert report["folders"] == [{"subject": "dog", "kid": made[0]["kid"], "event_id": made[0]["id"],
                                  "action": "skipped", "status": "EXPLICIT", "shade": 1}]
    hit = served.curator_ask({"question": "dog"})
    assert hit["found"] is True and hit["text"].startswith("# dog")
    assert served.curator_ask({"question": "zorbleflux"})["found"] is False
    with pytest.raises(conn.ConnectorError):
        served.curator_ask({"question": "  "})


def test_curator_never_reaches_the_reply(served):
    served.chat({"message": "Tell me about the dog", "persona": "Frankenstein", "register": "book"})
    turn = served.chat({"message": "the dog again?", "persona": "Frankenstein", "register": "movie"})
    folder_ids = {e["id"] for e in served.entries() if e["subject"].startswith(FOLDER_PREFIX)}
    hits = {p["content"] for p in turn["engines"]["erie"]["provenance"]}
    assert folder_ids and not hits & folder_ids  # a persona's ERIE never serves a folder
