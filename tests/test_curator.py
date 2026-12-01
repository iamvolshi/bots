"""Curator files the user's subjects, by the transcript case crawler method.

Real kernel and connector on tmp dirs; the model reply is a stub and the judge's
transport is a stub (test doubles). Every folder goes in through KATIE's
append path, born with its own KID; a change is a new folder that
supersedes the old one. Darren's scope: the user's life only.
"""
from __future__ import annotations

import json

import shutil
import threading
import time
from unittest.mock import patch
from pathlib import Path

import pytest

from bot import connector as conn
from bot.config import Route
from bot.engines import EngineLoop, curator
from bot.engines.curator_cases import EXPLICIT, FACT, GREY, case_file, find_cases, name_subject, shade_band, weigh, snapshot
from bot.engines.curator_judge import ChatJudge, judge_from_env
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


def test_a_stated_name_files_the_person_immediately(tmp_path):
    """Darren, Dec 1: "my name should immediately be made an object. with
    a KID and shit.. curator elle somebody". A name statement is a named
    subject: the Curator files the person EXPLICIT on the next pass."""
    loop = seeded_loop(tmp_path)
    t = say(loop, "My name is Darren")
    report = curator.file_record(loop.katie, loop.tempe)
    assert [(f.subject, f.action, f.status) for f in report] == [("darren", "filed", EXPLICIT)]
    folder = newest(loop.katie, "darren")
    assert folder.subject == "curator-folder-darren"
    assert loop.katie.kid_number(folder.kid) is not None  # born with its own KID
    assert f"(turn KID {loop.katie.kid_number(t.kid)}, {t.event_id})" in folder.content
    # Said again in other words, the same person: still one folder object.
    say(loop, "I am Darren")
    curator.file_record(loop.katie, loop.tempe)
    assert list(curator.latest_folders(loop.katie)) == ["darren"]


def test_i_am_tired_names_nobody(tmp_path):
    from bot.engines.curator_cases import named_in, stated_name

    assert stated_name("I am tired") is None
    assert named_in("I am tired") == []
    assert stated_name("Do you know my name?") is None
    assert stated_name("call me Darren") == "Darren"
    assert named_in("My name is Darren Hall")[0] == ("darren", "Darren Hall", "mention")


def test_any_introduced_name_files_that_person(tmp_path):
    """Nothing is locked to one name: whoever introduces themselves
    becomes the object, under the name they gave."""
    loop = seeded_loop(tmp_path)
    say(loop, "My name is Priya")
    report = curator.file_record(loop.katie, loop.tempe)
    assert [(f.subject, f.action, f.status) for f in report] == [("priya", "filed", EXPLICIT)]
    assert newest(loop.katie, "priya").subject == "curator-folder-priya"
    # A later introduction supersedes the speaker: the newest name stands.
    say(loop, "call me Sam")
    curator.file_record(loop.katie, loop.tempe)
    assert set(curator.latest_folders(loop.katie)) == {"priya", "sam"}


def test_self_disclosures_catalog_on_the_person_and_name_their_objects(tmp_path):
    """Darren, Dec 1: any input that gives information about the user
    gets figured out instantly and cataloged. The person is the CRM's
    central object; a fact a turn states files on their folder, and a
    thing the fact names files as its own object."""
    loop = seeded_loop(tmp_path)
    say(loop, "My name is Darren")
    dog_turn = say(loop, "My dog is named Idgy")
    say(loop, "I live in North Carolina and I play drums")
    curator.file_record(loop.katie, loop.tempe)
    latest = curator.latest_folders(loop.katie)
    assert set(latest) == {"darren", "idgy"}
    profile = latest["darren"].content
    assert "stated My dog is named Idgy" in profile
    assert "stated I live in North Carolina and I play drums" in profile
    kid = loop.katie.kid_number(dog_turn.kid)
    assert f"(turn KID {kid}, {dog_turn.event_id})" in latest["idgy"].content


def test_facts_before_a_name_file_under_user_then_the_name_carries_them(tmp_path):
    loop = seeded_loop(tmp_path)
    say(loop, "I work at Acme Corp")
    curator.file_record(loop.katie, loop.tempe)
    assert set(curator.latest_folders(loop.katie)) == {"user", "acme-corp"}
    say(loop, "My name is Priya")
    curator.file_record(loop.katie, loop.tempe)
    priya = newest(loop.katie, "priya").content
    assert "stated I work at Acme Corp" in priya


def test_transient_states_are_not_facts(tmp_path):
    from bot.engines.curator_cases import self_facts_in

    assert self_facts_in("I am tired") == []
    assert self_facts_in("I have a headache") == []
    assert self_facts_in("I have a question") == []
    assert self_facts_in("I am going to bed") == []
    assert self_facts_in("Do you know my name?") == []
    facts = self_facts_in("I live in Raleigh. I am a drummer.")
    assert [s for s, _ in facts] == ["I live in Raleigh", "I am a drummer"]
    assert self_facts_in("My dog is named Idgy")[0][1] == [("idgy", "Idgy")]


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
    # An opinion stays inside the shade band: not material, no new entry.
    say(loop, "I like dogs")
    again = curator.file_record(loop.katie, loop.tempe)
    assert [(f.subject, f.action, f.shade) for f in again] == [("dog", "skipped", 2)]
    assert "opinion on dogs" not in newest(loop.katie, "dog").content
    # A new question is material: a new entry that supersedes, with the opinion in it.
    say(loop, "What about the dog?")
    last = curator.file_record(loop.katie, loop.tempe)
    assert [(f.subject, f.action, f.shade) for f in last] == [("dog", "refiled", 3)]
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


class YesJudge:
    """A judge double that says yes to every candidate (named as a double)."""

    name = "yes-double"

    def __init__(self):
        self.calls = 0

    def judge(self, state, candidates):
        self.calls += 1
        return list(candidates)


class NoJudge(YesJudge):
    name = "no-double"

    def judge(self, state, candidates):
        self.calls += 1
        return []


class DownJudge(YesJudge):
    name = "down-double"

    def judge(self, state, candidates):
        self.calls += 1
        raise RuntimeError("stub: down")


def test_user_declared_is_explicit_and_machine_inferred_is_grey(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "Let's talk about the garden")
    say(loop, "The greenhouse needs water")
    say(loop, "Planted roses near the greenhouse today")
    cases = {c.subject: c for c in find_cases(loop.katie, YesJudge())}
    assert cases["garden"].status == EXPLICIT
    assert cases["greenhouse"].status == GREY  # inferred, and the judge said yes
    assert "- Inferred: judged by yes-double" in case_file(cases["greenhouse"])
    # Without a judge the word waits: only the named garden files.
    assert [c.subject for c in find_cases(loop.katie)] == ["garden"]
    # A GREY case the user later names turns EXPLICIT.
    say(loop, "Tell me about my greenhouse")
    assert {c.subject: c for c in find_cases(loop.katie)}["greenhouse"].status == EXPLICIT  # no judge needed


def test_shade_darkens_by_one_per_independent_support_and_is_black_by_the_eighth(tmp_path):
    loop = empty_loop(tmp_path)
    shades = []
    for n in range(10):
        say(loop, f"The greenhouse again, day {n}")
        say(loop, f"The greenhouse again, day {n}")  # the same words again: not independent
        got = {c.subject: c for c in find_cases(loop.katie, YesJudge())}.get("greenhouse")
        shades.append(got.shade if got else 0)
    # One mention is no flow yet; the opening instance is 1, then one per support.
    assert shades == [0, 2, 3, 4, 5, 6, 7, 8, 9, 9]
    case = {c.subject: c for c in find_cases(loop.katie, YesJudge())}["greenhouse"]
    assert case.supports == 9 and case.shade == 9
    # The 8-9 band: a judged inferred case is fact.
    assert case.status == FACT
    # A count is not a folder: nine supports with no judge is still no case.
    assert find_cases(loop.katie) == []
    seven = empty_loop(tmp_path / "seven")
    for n in range(7):
        say(seven, f"The greenhouse, note {n}")
    assert {c.subject: c for c in find_cases(seven.katie, YesJudge())}["greenhouse"].status == GREY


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


# -- the judge: the NIM_MODEL chat model, in tiers -------------------------------------------


NIM = "https://integrate.api.nvidia.com/v1"


class ChatStub:
    """A chat-completions transport double: one JSON reply per tier, logs each ask.

    `replies` is a list, one per call; a str is sent as the message content
    as-is (to test strict parsing), a dict is sent as JSON."""

    def __init__(self, replies=(), fail=False):
        self.calls, self.replies, self.fail = [], list(replies), fail

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, body))
        if self.fail:
            raise OSError("stub: down")
        r = self.replies[len(self.calls) - 1]
        return {"choices": [{"message": {"role": "assistant",
                                         "content": r if isinstance(r, str) else json.dumps(r)}}]}


def judge_with(stub):
    return ChatJudge(api_key="k", transport=stub)


def grey_talk(loop):
    say(loop, "The greenhouse is warm and the weather is odd")
    say(loop, "More weather talk, and the greenhouse roof leaks, sadly")
    say(loop, "Sadly the greenhouse door sticks")


T1 = {"probabilities": {"greenhouse": 0.6, "weather": 0.25, "sadly": 0.05, "none": 0.1}, "lasting": 1.5}


def test_ambiguity_goes_to_the_judge_in_three_tiers(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    stub = ChatStub([T1, {"probabilities": {"greenhouse": 0.7, "weather": 0.2, "none": 0.1}},
                     {"yes": {"greenhouse": 0.9}}])
    judge = judge_with(stub)
    cases = find_cases(loop.katie, judge)
    assert [c.subject for c in cases] == ["greenhouse"]
    assert cases[0].judged == "judged by nvidia/nemotron-3.5-bolt-e4b" and cases[0].status == GREY
    url, headers, body = stub.calls[0]
    assert url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer k"
    assert body["model"] == "nvidia/nemotron-3.5-bolt-e4b" and body["temperature"] == 0
    asks = [c[2]["messages"][1]["content"] for c in stub.calls]
    qs = [a.split("Question: ", 1)[1] for a in asks]
    assert "- The greenhouse is warm" in asks[0]
    assert '"greenhouse", "sadly", "weather"' in qs[0] and '"lasting"' in qs[0]  # choice + score
    assert '"greenhouse", "weather"' in qs[1] and "sadly" not in qs[1]  # narrowed
    assert '"yes"' in qs[2] and "weather" not in qs[2]  # under half of the best: one survivor
    assert [t["tier"] for t in judge.tiers] == [1, 2, 3] and judge.tiers[0]["lasting"] == 1.5
    find_cases(loop.katie, judge)
    assert len(stub.calls) == 3  # the same findings are not asked twice


def test_the_judge_can_keep_the_top_two_and_say_no(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    stub = ChatStub([{"probabilities": {"greenhouse": 0.5, "weather": 0.4, "sadly": 0.0, "none": 0.1}, "lasting": 2},
                     {"probabilities": {"greenhouse": 0.55, "weather": 0.45, "none": 0.0}},
                     {"yes": {"greenhouse": 0.2, "weather": 0.8}}])
    cases = find_cases(loop.katie, judge_with(stub))
    assert [c.subject for c in cases] == ["weather"]


def test_a_fenced_reply_parses_but_prose_is_a_failed_tier(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    fenced = "```json\n" + json.dumps(T1) + "\n```"
    stub = ChatStub([fenced, "Greenhouse is clearly the best one.", None])
    cases, waiting = weigh(snapshot(loop.katie), judge_with(stub))
    # Tier 2 failed: nothing files; every inferred word waits, with the reason.
    assert cases == [] and set(waiting) == {"greenhouse", "weather", "sadly"}
    assert all(r == "not judged (nvidia/nemotron-3.5-bolt-e4b failed: TierFailed: tier 2: JudgeError: the message is not one JSON object)"
               for r in waiting.values())


@pytest.mark.parametrize("bad", [
    {"probabilities": {"greenhouse": 0.6, "weather": 0.25, "none": 0.15}, "lasting": 1},  # a candidate missing
    {"probabilities": {"greenhouse": 1.6, "weather": 0.0, "sadly": 0.0, "none": 0.0}, "lasting": 1},  # not 0-1
    {"probabilities": {"greenhouse": 0.6, "weather": 0.25, "sadly": 0.05, "none": 0.1}, "lasting": 7},  # score 0-2
    {"probabilities": {"greenhouse": "high", "weather": 0, "sadly": 0, "none": 0}, "lasting": 1},
    ["not", "an", "object"],
])
def test_a_reply_out_of_shape_is_a_failed_tier_never_a_guess(tmp_path, bad):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    cases, waiting = weigh(snapshot(loop.katie), judge_with(ChatStub([bad])))
    # Tier 1 failed: nothing files; every inferred word waits.
    assert cases == [] and set(waiting) == {"greenhouse", "weather", "sadly"}
    assert all(r.startswith("not judged") for r in waiting.values())


def test_a_failed_tier_3_files_nothing(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    stub = ChatStub([T1, {"probabilities": {"greenhouse": 0.7, "weather": 0.2, "none": 0.1}},
                     {"yes": {"weather": 0.9}}])
    cases, waiting = weigh(snapshot(loop.katie), judge_with(stub))
    assert cases == [] and "greenhouse" in waiting
    assert waiting["greenhouse"] == ("not judged (nvidia/nemotron-3.5-bolt-e4b failed: TierFailed: tier 3: "
                                     "JudgeError: 'yes' must hold exactly ['greenhouse'])")


def test_a_failed_judge_never_drops_a_case(tmp_path):
    """Renamed in spirit (OCME-015-hack): a failed judge files nothing, and the
    words wait with the reason; a named subject is never dropped."""
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    say(loop, "Tell me about the castle")
    cases, waiting = weigh(snapshot(loop.katie), judge_with(ChatStub(fail=True)))
    assert [c.subject for c in cases] == ["castle"]  # the named subject stands
    assert set(waiting) == {"greenhouse", "weather", "sadly"}
    assert all(r == "not judged (nvidia/nemotron-3.5-bolt-e4b failed: TierFailed: tier 1: OSError: stub: down)"
               for r in waiting.values())
    curator.file_record(loop.katie, loop.tempe, judge=judge_with(ChatStub(fail=True)))
    assert list(curator.latest_folders(loop.katie)) == ["castle"]


def test_a_failed_tier_names_its_tier_and_cause_in_the_waiting_reason(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)
    _, waiting = weigh(snapshot(loop.katie), judge_with(ChatStub([T1, "Greenhouse, obviously."])))
    assert curator.file_record(loop.katie, loop.tempe, judge=judge_with(ChatStub([T1, "x"]))) == []
    assert waiting["greenhouse"] == ("not judged (nvidia/nemotron-3.5-bolt-e4b failed: TierFailed: tier 2: "
                                     "JudgeError: the message is not one JSON object)")


def test_a_long_cause_stays_on_one_short_line(tmp_path):
    loop = empty_loop(tmp_path)
    grey_talk(loop)

    def boom(url, headers, body):
        raise OSError("line one\nline two " + "x" * 500)
    reason = weigh(snapshot(loop.katie), judge_with(boom))[1]["greenhouse"]
    assert "\n" not in reason and len(reason) < 320
    assert reason.startswith("not judged (nvidia/nemotron-3.5-bolt-e4b failed: TierFailed: tier 1: OSError: line one line two x")


def test_a_named_subject_never_waits_on_the_judge(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "Tell me about Frankenstein's dog?")
    stub = ChatStub()
    assert [c.subject for c in find_cases(loop.katie, judge_with(stub))] == ["dog"]
    assert stub.calls == []  # no inferred word, so the judge is never asked
    assert [(c.subject, c.status) for c in find_cases(loop.katie)] == [("dog", EXPLICIT)]  # and none is needed


def test_judge_from_env():
    assert judge_from_env({}) is None
    for retired in ({"TYPESAFE_API_KEY": "k"}, {"CLM_BASE_URL": "http://127.0.0.1:8700", "CLM_API_KEY": "k"}):
        assert judge_from_env(retired) is None  # one judge, one transport
    nim = judge_from_env({"NIM_API_KEY": "k"})
    assert (nim.url, nim.api_key, nim.model, nim.name) == (
        "https://integrate.api.nvidia.com/v1/chat/completions", "k",
        "nvidia/nemotron-3.5-bolt-e4b", "nvidia/nemotron-3.5-bolt-e4b")
    swapped = judge_from_env({"NIM_API_KEY": "k", "NIM_MODEL": "some/other-model"})
    assert (swapped.model, swapped.name) == ("some/other-model", "some/other-model")  # one env var, no code change
    other = judge_from_env({"NIM_API_KEY": "k", "NIM_BASE_URL": "https://nim.example/v1/"})
    assert other.url == "https://nim.example/v1/chat/completions"
    assert judge_from_env({"NIM_BASE_URL": NIM}) is None  # a URL without a key is off


# -- OCME-015-hack: filing needs the judge; a folder re-files on material change only ----------


def repeated_words(loop):
    say(loop, "The creature was fire and Victor")
    say(loop, "Victor saw the creature near the fire")
    say(loop, "Fire, creature, Victor again")


def test_a_word_in_two_turns_with_no_judge_makes_no_folder(tmp_path):
    loop = empty_loop(tmp_path)
    repeated_words(loop)
    cases, waiting = weigh(snapshot(loop.katie), None)
    assert cases == [] and set(waiting) == {"creature", "fire", "victor"}
    assert waiting["fire"] == "not judged (no judge configured)"
    assert curator.file_record(loop.katie, loop.tempe) == [] and folders(loop.katie) == []


def test_a_judge_that_says_no_makes_no_folder(tmp_path):
    loop = empty_loop(tmp_path)
    repeated_words(loop)
    judge = NoJudge()
    assert curator.file_record(loop.katie, loop.tempe, judge) == []
    assert judge.calls == 1 and folders(loop.katie) == []
    assert weigh(snapshot(loop.katie), judge)[1]["fire"] == "judged by no-double: not a subject"


def test_a_judge_that_says_yes_makes_a_grey_folder(tmp_path):
    loop = empty_loop(tmp_path)
    repeated_words(loop)
    report = curator.file_record(loop.katie, loop.tempe, YesJudge())
    assert {(f.subject, f.status, f.action) for f in report} == {
        ("creature", GREY, "filed"), ("fire", GREY, "filed"), ("victor", GREY, "filed")}
    assert "- Inferred: judged by yes-double" in newest(loop.katie, "fire").content


def test_a_named_subject_files_explicit_without_a_judge(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "I love dogs")
    judge = DownJudge()
    [f] = curator.file_record(loop.katie, loop.tempe, judge)
    assert (f.subject, f.status, f.action) == ("dog", EXPLICIT, "filed")
    assert judge.calls == 0


def test_a_failed_judge_files_nothing_and_records_the_reason(tmp_path):
    loop = empty_loop(tmp_path)
    repeated_words(loop)
    assert curator.file_record(loop.katie, loop.tempe, DownJudge()) == []
    assert folders(loop.katie) == []
    waiting = weigh(snapshot(loop.katie), DownJudge())[1]
    assert waiting["victor"] == "not judged (down-double failed: RuntimeError: stub: down)"


def test_a_mention_only_turn_does_not_refile(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "Tell me about the castle")
    curator.file_record(loop.katie, loop.tempe)
    n = len(folders(loop.katie))
    say(loop, "The castle was grey")  # a mention: same status, same band, no question
    assert [(f.action) for f in curator.file_record(loop.katie, loop.tempe)] == ["skipped"]
    say(loop, "I like the castle")  # an opinion: still not material
    assert [(f.action) for f in curator.file_record(loop.katie, loop.tempe)] == ["skipped"]
    assert len(folders(loop.katie)) == n


def test_a_question_turn_refiles_and_supersedes(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "Tell me about the castle")
    curator.file_record(loop.katie, loop.tempe)
    old = newest(loop.katie, "castle")
    say(loop, "Who built the castle?")
    [f] = curator.file_record(loop.katie, loop.tempe)
    assert f.action == "refiled"
    assert newest(loop.katie, "castle").supersedes == old.event_id
    assert len([e for e in folders(loop.katie)]) == 2  # append-only: the old one stays


def test_a_shade_band_change_refiles(tmp_path):
    assert [shade_band(n) for n in range(1, 10)] == [0, 0, 0, 1, 1, 1, 1, 2, 2]  # 1-3, 4-7, 8-9
    loop = empty_loop(tmp_path)
    say(loop, "Tell me about the castle")  # the one question
    curator.file_record(loop.katie, loop.tempe)
    actions = []
    for n in range(8):  # mentions only: shade 2..9
        say(loop, f"the castle, note {n}")
        [f] = curator.file_record(loop.katie, loop.tempe)
        actions.append((f.shade, f.action))
    assert actions == [(2, "skipped"), (3, "skipped"), (4, "refiled"), (5, "skipped"), (6, "skipped"),
                       (7, "skipped"), (8, "refiled"), (9, "skipped")]
    assert len(folders(loop.katie)) == 3


def test_a_status_change_refiles(tmp_path):
    loop = empty_loop(tmp_path)
    say(loop, "The greenhouse is warm")
    say(loop, "The greenhouse roof leaks")
    curator.file_record(loop.katie, loop.tempe, YesJudge())
    assert newest(loop.katie, "greenhouse").content.startswith("# greenhouse\n- Status: GREY")
    say(loop, "I love my greenhouse")  # now EXPLICIT, and not a question
    [f] = curator.file_record(loop.katie, loop.tempe, YesJudge())
    assert (f.action, f.status) == ("refiled", EXPLICIT)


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
    assert served.curator.wait_idle()  # the Curator files on his own thread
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
    assert served.curator.wait_idle()
    turn = served.chat({"message": "the dog again?", "persona": "Frankenstein", "register": "movie"})
    assert served.curator.wait_idle()
    folder_ids = {e["id"] for e in served.entries() if e["subject"].startswith(FOLDER_PREFIX)}
    hits = {p["content"] for p in turn["engines"]["erie"]["provenance"]}
    assert folder_ids and not hits & folder_ids  # a persona's ERIE never serves a folder


# -- the reply never waits for the Curator (OCME-003b) ---------------------------------


class SlowJudgeStub:
    """A judge double that takes `seconds` to answer, like a slow reasoning model."""

    name = "slow stub"

    def __init__(self, seconds):
        self.seconds, self.started, self.done = seconds, threading.Event(), threading.Event()

    def judge(self, state, candidates):
        self.started.set()
        time.sleep(self.seconds)
        self.done.set()
        return list(candidates)


def slow_served(tmp_path, judge):
    data = tmp_path / "entity"
    shutil.copytree(SEED, data)
    persona = load_cartridge(ROOT / "cartridges" / "frankenstein.json")
    route = Route(provider="stub", model="stub-model", api_key="k", url="")
    return conn.boot_connector(persona, data, lambda *a: "stub reply", resolve=lambda m, r: route,
                               curator_judge=judge)


def chat(c, message):
    return c.handle("POST", "/chat", {"message": message, "persona": "Frankenstein", "register": "book"})


def test_a_chat_reply_never_waits_for_the_curators_judge(tmp_path):
    judge = SlowJudgeStub(3.0)
    c = slow_served(tmp_path, judge)
    chat(c, "The greenhouse is warm today")
    assert c.curator.wait_idle()  # one mention: no flow yet, the judge is not asked
    assert not judge.started.is_set()
    t0 = time.monotonic()
    turn = chat(c, "The greenhouse roof leaks")  # a flow: the judge is asked, slowly
    took = time.monotonic() - t0
    assert turn["engines"]["arche"]["reply"] == "stub reply"  # the same reply
    assert took < 1.0, f"the reply waited {took:.2f}s"
    assert judge.started.wait(2.0) and not judge.done.is_set()  # it came back mid-judgment
    # Chat goes on while the judge thinks: the judge holds no lock.
    t1 = time.monotonic()
    chat(c, "Hello again")
    assert time.monotonic() - t1 < 1.0
    assert c.curator.wait_idle(15.0) and judge.done.is_set()
    folders = {e["subject"]: e for e in c.entries() if e["subject"].startswith(FOLDER_PREFIX)}
    assert "curator-folder-greenhouse" in folders  # filed, after the reply
    assert c.loop.katie.verify_chain()[0]


def test_a_failed_filing_never_breaks_or_delays_the_reply(tmp_path):
    class BrokenJudgeStub:
        name = "broken stub"

        def judge(self, state, candidates):
            raise RuntimeError("stub: down")

    c = slow_served(tmp_path, BrokenJudgeStub())
    with patch.object(curator, "file_cases", side_effect=OSError("stub: disk full")):
        chat(c, "Tell me about the dog")
        turn = chat(c, "the dog again")
        assert turn["engines"]["arche"]["reply"] == "stub reply"
        assert c.curator.wait_idle()
    assert c.curator.last_error == "OSError: stub: disk full"
    turns = [e for e in c.entries() if e["subject"] == "turn"]
    assert len(turns) == 4  # every turn stands
    # The next filing works; a judge failure files no word, and names why.
    chat(c, "and the greenhouse, the greenhouse")
    chat(c, "greenhouse once more")
    assert c.curator.wait_idle() and c.curator.last_error is None
    assert "greenhouse" not in curator.latest_folders(c.loop.katie)
    assert c.curator.waiting["greenhouse"] == "not judged (broken stub failed: RuntimeError: stub: down)"
    assert "dog" in curator.latest_folders(c.loop.katie)


def test_curator_file_does_not_hold_chat_while_judging(tmp_path):
    judge = SlowJudgeStub(2.0)
    c = slow_served(tmp_path, judge)
    with c.lock:  # two turns recorded, no filing asked yet
        c.loop.katie.register_turn(stamp=c.loop.tempe.stamp(), channel_id=1, role="user", content="the greenhouse one")
        c.loop.katie.register_turn(stamp=c.loop.tempe.stamp(), channel_id=1, role="user", content="the greenhouse two")
    t = threading.Thread(target=lambda: c.handle("POST", "/curator/file", {}))
    t.start()
    assert judge.started.wait(2.0)
    t0 = time.monotonic()
    chat(c, "hi")
    assert time.monotonic() - t0 < 1.0
    t.join(10.0)
    assert c.curator.wait_idle(10.0)
