"""Reply-tag + thread-history tests — the 2026-11-05 #volvabard bugs.

Bug 1, 11:05 ET: Darren wrote "Elara @ARCHETRON introduce
yourselves..." and ARCHETRON answered "@ARCHETRON Elara, I am
ARCHETRON..." — he tagged HIMSELF instead of Elara. The model
generates the leading tag; nothing validated it, and the
addressee list was empty (the only mention was the bot itself),
so the model had no one else to tag. Rule: a reply tags the
person it is answering, never itself.

Bug 2, 11:26 ET, Neeraj-TEMPE thread: Darren asked "@ARCHETRON
Hello?" and ARCHETRON answered "ARCHETRON: Hey Darren. ... You
told me to say hello to Neeraj, but I don't see him yet." Two
faults in one reply: (a) the speaker attribution leaked into
the output as a "ARCHETRON:" prefix; (b) Neeraj had tagged him
at 11:24 in the SAME thread, two messages up, and he could not
see it — history was only written when the bot replied
(_record_exchange), so a message it did not answer was never
recorded anywhere, and history was keyed by channel id alone,
so a thread was blind to its parent channel.

No test here needs a token, a network, or Discord.
"""
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot.bot import fix_reply_tags, reply_addressee
from bot.mentions import resolve_mentions

ELARA_ID = 1567844654722846760
ARCHETRON_ID = 1567893170962833508
DARREN_ID = 1500742985783050280
NEERAJ_ID = 999000111222333444


# -- bug 1: who the reply tags ---------------------------------------

def test_reply_addressee_darren_tagging_both_bots_is_the_other_bot():
    # Darren tags both bots: each bot answers the OTHER bot.
    assert reply_addressee(
        "Darren", ["Elara"], "introduce yourselves", "ARCHETRON"
    ) == "Elara"
    assert reply_addressee(
        "Darren", ["ARCHETRON"], "introduce yourselves", "Elara"
    ) == "ARCHETRON"


def test_reply_addressee_speaker_when_talking_alone():
    assert reply_addressee("Elara", [], "You're quiet tonight.", "ARCHETRON") == "Elara"
    assert reply_addressee("Darren", [], "Hello?", "ARCHETRON") == "Darren"
    # The bot talking to itself is never the addressee.
    assert reply_addressee("ARCHETRON", [], "hello", "ARCHETRON") is None


def test_reply_addressee_plain_named_person_in_prompt():
    # The live 11:05 case: "Elara @ARCHETRON introduce..." —
    # Elara is named in plain words, never tagged.
    assert reply_addressee(
        "Darren", [], "Elara introduce yourselves to each other", "ARCHETRON"
    ) == "Elara"
    # No one named: the speaker, talking to the bot alone.
    assert reply_addressee("Darren", [], "hello", "ARCHETRON") == "Darren"


def test_reply_addressee_bot_speaker_beats_passing_mention():
    # Bug hunt, live 2026-11-05, 18:29 ET, #volvabard check-in:
    # ARCHETRON says to Elara "We both stayed when Darren
    # called" and Elara answered "@HACKASS — ARCHETRON, then
    # plain talk it is." Darren is only named in passing — the
    # speaker is who the reply is to.
    assert reply_addressee(
        "ARCHETRON", [],
        "yeah, I hold it together. You move through it slow. "
        "We both stayed when Darren called. That counts for more "
        "than talk.",
        "Elara",
    ) == "ARCHETRON"
    # Same slip, Caveman the same evening: Elara says "Darren
    # called, so I stayed" to Caveman, and he answered @HACKASS.
    assert reply_addressee(
        "Elara", [],
        "still here. Darren called, so I stayed. You by the river too?",
        "Caveman",
    ) == "Elara"
    # Same shape as the 11:33/11:36 ET slips: a bot message that
    # names Darren while talking to the bot.
    assert reply_addressee(
        "ARCHETRON", [],
        "Darren asked us to introduce ourselves",
        "Elara",
    ) == "ARCHETRON"
    # A human speaker keeps the old rule: Darren naming someone
    # in plain words is an instruction about them, not a passing
    # mention — "Elara was quiet tonight" to ARCHETRON is about
    # Elara, and the 11:05 case above still holds.
    assert reply_addressee(
        "Darren", [], "Elara was quiet tonight", "ARCHETRON"
    ) == "Elara"


def test_fix_strips_self_tag_and_tags_the_addressee():
    # The exact live reply, fixed.
    fixed = fix_reply_tags(
        "@ARCHETRON Elara, I am ARCHETRON — the assembled machine itself.",
        "ARCHETRON", "Elara",
    )
    assert fixed == "@Elara, I am ARCHETRON — the assembled machine itself."
    assert "@ARCHETRON" not in fixed
    # Resolved, it is a real mention of Elara, not of the bot.
    assert resolve_mentions(fixed, []) == (
        "<@1567844654722846760>, I am ARCHETRON — the assembled machine itself."
    )


def test_fix_strips_leading_self_name_label():
    # The exact live 11:26 leak: "ARCHETRON: Hey Darren."
    fixed = fix_reply_tags("ARCHETRON: Hey Darren.", "ARCHETRON", "Darren")
    assert fixed == "@Darren Hey Darren."
    assert not fixed.startswith("ARCHETRON")
    assert fixed.startswith("@Darren")
    for sep in ("—", "-"):
        assert fix_reply_tags(
            f"ARCHETRON {sep} Hey Darren.", "ARCHETRON", "Darren"
        ) == "@Darren Hey Darren."
    # A self-tag in resolved <@id> form is stripped too.
    assert fix_reply_tags(
        f"<@{ARCHETRON_ID}> Elara, hi.", "ARCHETRON", "Elara"
    ) == "@Elara, hi."


def test_fix_never_tags_itself():
    assert fix_reply_tags("@ARCHETRON hello", "ARCHETRON", None) == "hello"
    assert fix_reply_tags("hello @ARCHETRON", "ARCHETRON", "Elara") == (
        "@Elara hello"
    )
    # Even a wrong addressee equal to self is treated as none.
    assert fix_reply_tags("hello", "ARCHETRON", "ARCHETRON") == "hello"


def test_fix_leaves_a_correct_tag_alone_and_prepends_when_missing():
    assert fix_reply_tags("@Elara hello", "ARCHETRON", "Elara") == "@Elara hello"
    assert fix_reply_tags("I am here.", "ARCHETRON", "Elara") == "@Elara I am here."
    assert fix_reply_tags("Hello.", "ARCHETRON", "Darren") == "@Darren Hello."
    # A reply opening with the addressee's plain name gets tagged, not doubled.
    assert fix_reply_tags("Elara, I am here.", "ARCHETRON", "Elara") == (
        "@Elara, I am here."
    )


def test_identity_block_tells_the_model_whose_tag_to_use():
    from bot.known_persons import identity_block

    block = identity_block(
        self_name="ARCHETRON",
        self_description="the whole machine",
        speaker_id=DARREN_ID,
        speaker_display="HACKASS",
        addressee_names=("Elara",),
    )
    assert "Start your reply with @Elara" in block
    assert "Never write @ARCHETRON" in block


# -- bug 2: a seen message is visible to the next reply --------------

def _bot(tmp_path, persona_name="ARCHETRON"):
    from bot.bot import VolshiBot
    from bot.config import Config
    from bot.engines import EngineLoop
    from bot.persona import load_cartridge

    cartridge = (
        Path(__file__).resolve().parent.parent
        / "cartridges" / f"{persona_name.lower()}.json"
    )
    loop = EngineLoop(data_dir=tmp_path / persona_name.lower())
    loop.boot()
    bot = VolshiBot(
        Config(discord_token="x", model_api_key="x"),
        load_cartridge(cartridge),
        logging.getLogger("test"),
        engines=loop,
    )
    return bot


def _message(author_id, author_name, channel, text, mentions=()):
    return SimpleNamespace(
        author=SimpleNamespace(
            id=author_id, display_name=author_name, name=author_name, bot=False
        ),
        guild=SimpleNamespace(id=1),
        channel=channel,
        mentions=list(mentions),
        content=text,
    )


@pytest.mark.asyncio
async def test_unanswered_tag_is_visible_to_the_next_reply(tmp_path):
    """The live Neeraj case: Neeraj tags ARCHETRON, the bot does
    not answer that message, Darren asks two messages later —
    the next reply's prompt must still carry Neeraj's turn."""
    import bot.model as m

    seen = {}

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {"content": "Hey Darren."}}]}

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
    bot = _bot(tmp_path)
    thread = SimpleNamespace(id=777, name="neeraj-tempe", parent=None)
    # Neeraj tags the bot in the thread; the bot does NOT reply
    # (rate limit / no trigger / model error — any of them).
    neeraj_msg = _message(
        NEERAJ_ID, "Neeraj", thread,
        "@ARCHETRON hi, I'm Neeraj, I'm building the TEMPE harness.",
        mentions=[SimpleNamespace(id=ARCHETRON_ID)],
    )
    bot._note_seen(neeraj_msg, neeraj_msg.content)
    # Darren asks in the same thread. The prompt must carry Neeraj.
    darren_msg = _message(
        DARREN_ID, "HACKASS", thread, "@ARCHETRON Hello?",
        mentions=[SimpleNamespace(id=ARCHETRON_ID)],
    )
    reply, _ctx = await bot._generate(
        darren_msg, "Hello?", speaker="Darren", addressees=[]
    )
    assert reply == "@Darren Hey Darren."
    user_msgs = [msg for msg in seen["messages"] if msg["role"] == "user"]
    # The history turns ride as user-role messages before the
    # final user message — Neeraj's turn is among them.
    assert any(
        msg["content"].startswith("Neeraj: @ARCHETRON hi, I'm Neeraj")
        for msg in user_msgs
    )
    # The final user message is Darren's own turn.
    assert user_msgs[-1]["content"] == "Darren: Hello?"
    # ...and Neeraj is in the durable K-record, so a restart keeps him too.
    assert any("Neeraj" in t.content for t in bot._engines.katie.turns(777))


def test_history_for_merges_parent_channel_turns(tmp_path):
    """A thread sees the room it came from: parent #general turns
    are in the thread's history lookup."""
    bot = _bot(tmp_path)
    general = SimpleNamespace(id=100, name="general", parent=None)
    thread = SimpleNamespace(id=777, name="neeraj-tempe", parent=general)
    bot._history[100].append(
        {"role": "user", "content": "hello from general",
         "speaker": "Neeraj", "day": 20762, "tick": 1}
    )
    bot._history[777].append(
        {"role": "user", "content": "hello from the thread",
         "speaker": "Darren", "day": 20762, "tick": 2}
    )
    out = bot._history_for(thread)
    assert [t["content"] for t in out] == [
        "hello from general", "hello from the thread",
    ]
    # A plain channel is unchanged.
    assert [t["content"] for t in bot._history_for(general)] == [
        "hello from general"
    ]


@pytest.mark.asyncio
async def test_generate_tags_the_speaking_bot_not_a_passing_darren(tmp_path):
    """End-to-end for the live 18:29 ET bug: ARCHETRON says to
    Elara "We both stayed when Darren called" and the reply that
    goes out must tag @ARCHETRON, never @Darren/@HACKASS — and
    the engine context handed to the model must say the same."""
    import bot.model as m

    seen = {}

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {
                "content": "then plain talk it is. You hold it "
                "together. I pull it apart, slowly."
            }}]}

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
    bot = _bot(tmp_path, persona_name="Elara")
    message = SimpleNamespace(
        author=SimpleNamespace(
            id=ARCHETRON_ID, display_name="ARCHETRON",
            name="ARCHETRON", bot=True,
        ),
        guild=SimpleNamespace(id=1),
        channel=SimpleNamespace(id=123),
        mentions=[SimpleNamespace(id=ELARA_ID)],
        content="@Elara yeah, I hold it together. You move through "
        "it slow. We both stayed when Darren called. That counts "
        "for more than talk.",
    )
    reply, _ctx = await bot._generate(
        message,
        "yeah, I hold it together. You move through it slow. "
        "We both stayed when Darren called. That counts for more "
        "than talk.",
        speaker="ARCHETRON", addressees=[],
    )
    assert reply == (
        "@ARCHETRON then plain talk it is. You hold it together. "
        "I pull it apart, slowly."
    )
    assert "@Darren" not in reply and "@HACKASS" not in reply
    system_text = "\n".join(
        msg["content"]
        for msg in seen["messages"]
        if msg["role"] == "system"
    )
    assert "Start your reply with @ARCHETRON" in system_text
    assert "Start your reply with @Darren" not in system_text


@pytest.mark.asyncio
async def test_generate_never_leaks_its_own_speaker_label(tmp_path):
    """End-to-end at _generate level: the model returns a reply
    prefixed with its own name, and the reply that comes out
    must not carry it."""
    import bot.model as m

    class FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"choices": [{"message": {
                "content": "ARCHETRON: Hey Darren. I'm here."
            }}]}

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
            return FakeResp()

    m.aiohttp.ClientSession = FakeSession
    bot = _bot(tmp_path)
    message = SimpleNamespace(
        author=SimpleNamespace(
            id=DARREN_ID, display_name="HACKASS", name="HACKASS", bot=False
        ),
        guild=SimpleNamespace(id=1),
        channel=SimpleNamespace(id=123),
        mentions=[SimpleNamespace(id=ARCHETRON_ID)],
        content="@ARCHETRON Hello?",
    )
    reply, _ctx = await bot._generate(
        message, "Hello?", speaker="Darren", addressees=[]
    )
    assert reply == "@Darren Hey Darren. I'm here."
    assert not reply.startswith("ARCHETRON")
    assert "@ARCHETRON" not in reply
