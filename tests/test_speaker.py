"""Speaker attribution tests — the 2026-11-05 #volvabard bot-to-bot mess.

Live failure, 10:43-10:46 ET: Elara said "@ARCHETRON / You're quiet
tonight..." and ARCHETRON answered "Start chatting with who?" — he
was handed her words with no speaker attached, so he treated them
as Darren's. Darren's "@ARCHETRON i want you to start chatting to
@Elara" mentions BOTH bots, and Elara read it as being asked to talk
to herself ("You want me to talk to myself, with you watching?").

Rule that must not drift: every message the model sees carries its
speaker, every history turn carries its speaker, and the engine
context carries who the bot is, who is speaking, and who was
addressed. No test here needs a token, a network, or Discord.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.bot import (
    addressee_names,
    attributed_history,
    attributed_user_text,
    readable_text,
    speaker_for,
)
from bot.known_persons import identity_block

ELARA_ID = 1567844654722846760
ARCHETRON_ID = 1567893170962833508
DARREN_ID = 1500742985783050280


def _member(person_id, display_name):
    return SimpleNamespace(id=person_id, display_name=display_name, name=display_name)


def _message(author_id, author_name, mentions=()):
    return SimpleNamespace(
        author=SimpleNamespace(
            id=author_id, display_name=author_name, name=author_name, bot=True
        ),
        mentions=list(mentions),
    )


# (a) A message from Elara to ARCHETRON names Elara as speaker.
def test_elara_to_archetron_prompt_names_elara():
    speaker = speaker_for(ELARA_ID, "Elara")
    assert speaker == "Elara"
    text = attributed_user_text(speaker, [], "You're quiet tonight.")
    assert text == "Elara: You're quiet tonight."
    assert not text.startswith("Darren")
    assert "Darren" not in text


# (b) A message from Darren names Darren.
def test_darren_prompt_names_darren():
    speaker = speaker_for(DARREN_ID, "HACKASS")
    assert speaker == "Darren"
    text = attributed_user_text(speaker, ["ARCHETRON"], "start chatting to Elara")
    assert text == "Darren (to ARCHETRON): start chatting to Elara"


# (c) The two speakers are never confused.
def test_speakers_are_not_confused():
    elara = attributed_user_text(speaker_for(ELARA_ID, "Elara"), [], "hello")
    darren = attributed_user_text(speaker_for(DARREN_ID, "x"), [], "hello")
    assert elara != darren
    assert elara.startswith("Elara:")
    assert darren.startswith("Darren:")
    # An unknown author is never given a known person's name.
    assert speaker_for(999999, "Somebody") == "Somebody"
    assert speaker_for(999999, "") == "Someone"
    assert speaker_for(None, "") == "Someone"


# (d) A bot-to-bot reply addresses the other bot by name.
def test_bot_to_bot_identity_block_names_the_other_bot():
    block = identity_block(
        self_name="ARCHETRON",
        self_description="the whole machine",
        speaker_id=ELARA_ID,
        speaker_display="Elara",
        addressee_names=(),
    )
    assert "YOU ARE ARCHETRON" in block
    assert "SPEAKING TO YOU NOW: Elara" in block
    assert "fellow persona" in block
    assert "Answer Elara by name" in block
    assert "you are not talking to yourself" in block
    # And the other way round: Elara is told who ARCHETRON is.
    block2 = identity_block(
        self_name="Elara",
        self_description="the singer",
        speaker_id=ARCHETRON_ID,
        speaker_display="ARCHETRON",
        addressee_names=(),
    )
    assert "SPEAKING TO YOU NOW: ARCHETRON" in block2
    assert "Answer ARCHETRON by name" in block2
    # Darren speaking: the block says maker, never fellow persona.
    block3 = identity_block(
        self_name="ARCHETRON",
        self_description="the whole machine",
        speaker_id=DARREN_ID,
        speaker_display="HACKASS",
        addressee_names=("ARCHETRON", "Elara"),
    )
    assert "SPEAKING TO YOU NOW: Darren" in block3
    assert "the maker" in block3
    assert "fellow persona" not in block3
    assert "ADDRESSED TO (besides you): Elara." in block3


def test_readable_text_turns_ids_into_names():
    assert readable_text(f"<@{ELARA_ID}> hello") == "@Elara hello"
    assert readable_text(f"talk to <@{ARCHETRON_ID}>") == "talk to @ARCHETRON"
    # Unknown ids are left exactly as they are — never invented.
    assert readable_text("<@999999> hello") == "<@999999> hello"
    assert readable_text("no mentions here") == "no mentions here"


def test_addressees_exclude_self_but_keep_the_other_bot():
    message = _message(
        DARREN_ID, "HACKASS",
        mentions=(_member(ARCHETRON_ID, "ARCHETRON"), _member(ELARA_ID, "Elara")),
    )
    # From ARCHETRON's side, the other addressee is Elara.
    assert addressee_names(message, ARCHETRON_ID) == ["Elara"]
    # From Elara's side, the other addressee is ARCHETRON.
    assert addressee_names(message, ELARA_ID) == ["ARCHETRON"]


def test_history_turns_carry_their_speaker():
    history = [
        {"role": "user", "content": "You're quiet tonight.", "speaker": "Elara"},
        {"role": "assistant", "content": "I'm here.", "speaker": "ARCHETRON"},
        {"role": "user", "content": "hello", "speaker": "Darren"},
    ]
    out = attributed_history(history, "ARCHETRON")
    assert out[0]["content"] == "Elara: You're quiet tonight."
    assert out[1]["content"] == "ARCHETRON: I'm here."
    assert out[2]["content"] == "Darren: hello"
    # A turn recorded before this fix has no speaker: never guessed.
    legacy = attributed_history(
        [{"role": "user", "content": "hi"}], "ARCHETRON"
    )
    assert legacy[0]["content"] == "Someone: hi"


def test_engine_context_carries_speaker_and_self(tmp_path):
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    ctx = loop.run(
        user_text="You're quiet tonight.",
        channel_id=123,
        trigger="reply",
        author_id=ELARA_ID,
        author_name="Elara",
        self_name="ARCHETRON",
        self_description="the whole machine",
        addressee_names=(),
    )
    text = ctx.to_text()
    assert "YOU ARE ARCHETRON" in text
    assert "SPEAKING TO YOU NOW: Elara" in text
    assert "Answer Elara by name" in text
    # A Darren turn says maker, not fellow persona.
    ctx2 = loop.run(
        user_text="hello",
        channel_id=123,
        trigger="reply",
        author_id=DARREN_ID,
        author_name="Darren",
        self_name="ARCHETRON",
        self_description="the whole machine",
    )
    assert "SPEAKING TO YOU NOW: Darren" in ctx2.to_text()
    assert "the maker" in ctx2.to_text()


def test_a_stated_name_names_the_speaker_from_the_record(tmp_path):
    """The connector's speaker label is generic ("Audit UI"); once the
    user states their name, the record names them, in every voice's
    block, the turn they say it and after (Darren, Dec 1)."""
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / "entity")
    loop.boot()
    ctx = loop.run(
        user_text="My name is Darren",
        channel_id=1,
        trigger="connector",
        author_name="Audit UI",
        self_name="Frankenstein",
        self_description="the creature",
        register="book",
    )
    assert "SPEAKING TO YOU NOW: Darren." in ctx.to_text()
    assert "The record names the speaker: Darren." in ctx.to_text()
    assert "Audit UI" not in ctx.to_text().split("SPEAKING TO YOU NOW")[1].splitlines()[0]
    # Another voice, a later turn: the record still names him.
    ctx2 = loop.run(
        user_text="Do you know my name?",
        channel_id=1,
        trigger="connector",
        author_name="Audit UI",
        self_name="Frankenstein",
        self_description="the creature",
        register="movie",
    )
    assert "SPEAKING TO YOU NOW: Darren." in ctx2.to_text()
    assert "answer with the name" in ctx2.to_text()


def test_the_record_names_whoever_introduced_themselves(tmp_path):
    """The speaker line follows the record, not a hardcoded name: a
    different introduction names a different speaker."""
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / "entity")
    loop.boot()
    ctx = loop.run(
        user_text="My name is Priya",
        channel_id=1,
        trigger="connector",
        author_name="Audit UI",
        self_name="Frankenstein",
        self_description="the creature",
        register="young-frankenstein",
    )
    assert "SPEAKING TO YOU NOW: Priya." in ctx.to_text()
    assert "The record names the speaker: Priya." in ctx.to_text()


def test_stated_facts_reach_every_voice_from_the_record(tmp_path):
    """The record is the CRM: a fact stated once rides every later
    voice's block, in the speaker's words, with its turn KID."""
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / "entity")
    loop.boot()
    loop.run(
        user_text="My name is Darren. My dog is named Idgy.",
        channel_id=1, trigger="connector", author_name="Audit UI",
        self_name="Frankenstein", self_description="the creature", register="book",
    )
    ctx = loop.run(
        user_text="What is my dog's name?",
        channel_id=1, trigger="connector", author_name="Audit UI",
        self_name="Frankenstein", self_description="the creature",
        register="young-frankenstein",
    )
    text = ctx.to_text()
    assert "KNOWN ABOUT DARREN" in text
    assert '"My dog is named Idgy" (turn KID' in text
    # A transient state never enters the known facts.
    ctx2 = loop.run(
        user_text="I am tired",
        channel_id=1, trigger="connector", author_name="Audit UI",
        self_name="Frankenstein", self_description="the creature", register="movie",
    )
    assert "tired" not in ctx2.to_text().split("KNOWN ABOUT")[1].split("ARCHE")[0]


def test_resumed_history_keeps_speaker(tmp_path):
    from bot.engines import EngineLoop

    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    ctx = loop.run(
        user_text="You're quiet tonight.",
        channel_id=123,
        trigger="reply",
        author_id=ELARA_ID,
        author_name="Elara",
    )
    loop.record_reply(
        channel_id=123, reply="I'm here.", ctx=ctx, author_name="ARCHETRON"
    )
    turns = loop.resume_turns(123)
    assert turns[0]["speaker"] == "Elara"
    assert turns[1]["speaker"] == "ARCHETRON"


@pytest.mark.asyncio
async def test_generate_sends_speaker_to_the_model(tmp_path):
    """End-to-end at _generate level: the exact live failure.

    Elara's "@ARCHETRON / You're quiet tonight." arriving at
    ARCHETRON must reach the model as "Elara: You're quiet
    tonight." with an engine context naming Elara as the speaker
    and ARCHETRON as the bot — never as a bare user turn.
    """
    import logging

    import bot.bot as b
    import bot.model as m
    from bot.bot import VolshiBot
    from bot.config import Config
    from bot.engines import EngineLoop
    from bot.persona import load_cartridge

    seen = {}

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": "I'm here, Elara."}}]}

        async def text(self):
            return ""

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            seen["messages"] = json["messages"]
            return FakeResp()

    m.aiohttp.ClientSession = FakeSession
    loop = EngineLoop(data_dir=tmp_path / "archetron")
    loop.boot()
    cartridge = Path(__file__).resolve().parent.parent / "cartridges" / "archetron.json"
    bot = VolshiBot(
        Config(discord_token="x", model_api_key="x"),
        load_cartridge(cartridge),
        logging.getLogger("test"),
        engines=loop,
    )
    message = SimpleNamespace(
        author=SimpleNamespace(
            id=ELARA_ID, display_name="Elara", name="Elara", bot=True
        ),
        guild=SimpleNamespace(id=1),
        channel=SimpleNamespace(id=123),
        mentions=[SimpleNamespace(id=ARCHETRON_ID)],
        content="@ARCHETRON You're quiet tonight.",
    )
    reply, _ctx = await bot._generate(
        message, "You're quiet tonight.",
        speaker="Elara", addressees=[],
    )
    # Tag fix (2026-11-05, 11:05 ET): a reply to Elara opens with
    # her tag — the model must never tag itself instead.
    assert reply == "@Elara I'm here, Elara."
    user_msgs = [msg for msg in seen["messages"] if msg["role"] == "user"]
    assert len(user_msgs) == 1
    assert user_msgs[0]["content"] == "Elara: You're quiet tonight."
    engine = [msg for msg in seen["messages"] if msg["role"] == "system"][1]
    assert "YOU ARE ARCHETRON" in engine["content"]
    assert "SPEAKING TO YOU NOW: Elara" in engine["content"]
    assert "Answer Elara by name" in engine["content"]
