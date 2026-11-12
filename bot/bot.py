"""Discord client for the VOLSHi bots — ARCHETRON and Elara, one codebase.

This file is persona-independent: the persona comes from a cartridge
(bot/persona.py, cartridges/*.json), the loop comes from the engines
(bot/engines/, ARCHE directing TEMPE -> KATIE -> ERIE -> ELLE).
One entrypoint, CARTRIDGE picks the persona — two bots, one engine
layer. A new forge persona is a new cartridge file; this file does
not change.

Behaviour (Darren's rules, 2026-11-05):
- Reply when mentioned, when replied to, or on !<persona> / !help.
- Other bots are NOT ignored: a bot that mentions it or replies
  to it gets an answer, same as a person. Bot-authored !commands
  are ignored, so two bots cannot command-loop each other.
- Free-up rule (2026-11-05, Darren: "free them up — they only
  talk 3-4 passes then shut up"): bot-to-bot replies bypass the
  5-second per-user rate limit, which was silently eating fast
  bot replies and killing the chain with no trace. Instead a
  bot-to-bot chain is capped at 3 replies per bot per
  channel (Darren, 2026-11-05: "make it 5 auto messages a
  piece", "20 too many"; 2026-11-11: "5 replies may be too
  much" — cut to 3); a human message resets the chain.
  Humans still get max 1 reply per 5 seconds (see ratelimit.py).
- Reply delay (Darren, 2026-11-05: "i need them to wait at
  least 5 seconds before they reply"; that evening: "crank it
  to 15 seconds"): every reply waits at least 15 seconds from
  the triggering message before it is sent, in _send (see
  REPLY_DELAY_S). The model call may already have taken part
  of that time, so the wait is only the remainder — the delay
  is a pause, never a drop, so it does not break the free-up
  rule: bot-to-bot chains still run to the 3-reply cap, just
  no faster than one reply per 15s.
- Stop words (Darren, 2026-11-05 evening: "shut up", "or Hush"):
  a human saying "shut up" or "hush" in a channel shushes the
  bot in that channel — no reply to that message, no bot-to-bot
  reply, no ambient reply, no room starter — until a human
  speaks again. "stop" on its own does not do this: it resets
  the chain and the bots keep going, which is what happened
  live at 20:28 ET.
- Every dropped reply is logged, never silent: a rate-limit
  drop, a chain-cap drop, a model-error drop, and an ambient
  candidate dropped by cooldown all leave a warning line, so a
  stall can be diagnosed from the console instead of looking
  like the bot is deaf. A message that names the bot in plain
  text ("@ARCHETRON") without a real mention object is a
  TRIGGER, not a drop (2026-11-05, 18:44 ET hang): the mention
  objects can go missing while the text is right there, and
  the bot must answer anyway.
- A real question to the room is never eaten by the ambient
  cooldown (2026-11-05, 18:44 ET hang): if it ends with "?",
  it gets an answer even inside the 30 minutes. The cooldown
  still caps unsolicited ambient chatter.
- Never answer itself. Guild messages only: DMs are ignored in v1.
- No moderation, no voice, no @everyone, no unsolicited DMs.
- Messages over 1000 chars get a short deflection.

Ambient mode: VOLSHi only, #volvabard and #general. Someone who
speaks does not get silence (Darren, 2026-11-05): a first message
after a silence, or a real question to the room, always gets an
answer. The model may PASS only on a join greeting or a self-started
conversation. Guardrails (the claim is a shared file, the rest
are in-memory):
- max 1 ambient reply per channel per 30 minutes
- never two of its messages in a row without a person replying
- ambient replies are to people only, never to other bots
- a message addressed to someone else is theirs to answer —
  ambient stays out (Darren, 2026-11-11: "they are just swarming")
- one ambient reply per message across ALL bots: the first bot
  to claim the message id in the shared data/ambient-claims/
  dir sends it, the rest stay quiet (same rule, same night)
- it greets a new member once, in #general
- it may start one conversation per channel per 24 hours, only
  after 4 hours of silence in that channel

Memory, honest: durable. Every turn is registered in the K-record
(data/<persona>/k-record.jsonl, hash-chained, append-only) with
TEMPE day/tick provenance, and read back on boot — a restart
resumes where the last run left off. Short-term context for the
model is still the last 8 turns per channel; the record behind
it is the whole history. The bot knows ARCHETRON, Elara, and
Darren by id from the first boot (see bot/known_persons.py).

Watchdog (bug fix, 2026-11-05): the live bots had no heartbeat,
no on_error/on_disconnect/on_resumed/on_connect, no try/except
around on_message, and a logger with propagate=False — a dead
gateway meant silence, no error anywhere. This client logs
connect/disconnect/resume, logs every event error with a
traceback, wraps on_message and _send, and logs a heartbeat line
every 10 minutes so a silent process is visible in the console.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import traceback
from collections import defaultdict, deque
from pathlib import Path

import discord
from discord.ext import tasks

from .config import Config
from .engines import EngineContext, EngineLoop
from .known_persons import (
    BOT_NAMES,
    KNOWN_MEMBERS,
    KNOWN_PERSONS,
    find_named_person,
    speaker_name,
)
from .mentions import MENTIONS, resolve_mentions_with_report
from .model import ModelError, generate_reply
from .persona import Persona
from .ratelimit import RateLimiter

MAX_MESSAGE_CHARS = 1000
HISTORY_TURNS = 8
# Free-up rule (2026-11-05): bot-to-bot replies per bot per
# channel before a human must speak. 5 a piece (Darren,
# 2026-11-05: "20 too many") — a short exchange, not a loop,
# so a runaway pair stops instead of burning model credit
# forever. Each bot counts its own replies; a human message
# resets the count.
BOT_CHAIN_LIMIT = 3
# Reply delay (Darren, 2026-11-05 evening: "crank it to 15
# seconds", up from 5): minimum seconds between the
# triggering message and the bot's reply being sent. One place
# only — _send enforces it for every reply type (mentions,
# replies, commands, ambient, join greets, starters).
REPLY_DELAY_S = 15.0
AMBIENT_COOLDOWN_S = 30 * 60
# Swarm rule (Darren, 2026-11-11, 20:44 ET: "they are just
# swarming"): one ambient reply per message across ALL bots.
# Each bot is its own process with its own in-memory cooldown,
# so the cooldowns never coordinated — all three answered the
# same message at 19:58 ET. The claim is a file in a SHARED
# dir (data/ambient-claims/, one dir for all personas on the
# box), created atomically: the first bot to claim a message
# id sends the ambient reply, the rest stay quiet. Claims
# expire after an hour so a stale file can never silence a
# channel forever.
AMBIENT_CLAIM_TTL_S = 3600
GREET_AFTER_SILENCE_S = 6 * 3600
STARTER_AFTER_SILENCE_S = 4 * 3600
STARTER_COOLDOWN_S = 24 * 3600
HEARTBEAT_MINUTES = 10


def trigger_kind(
    text: str, mentioned: bool, replied_to: bool, author_is_bot: bool,
    command: str,
) -> str | None:
    """Decide whether a message triggers a reply, without Discord I/O.

    Returns "help", "reply", or None. Other bots are allowed in: a
    bot that mentions it or replies to it gets an answer.
    Bot-authored !commands are not triggers.
    """
    if text == "!help":
        return None if author_is_bot else "help"
    if mentioned or replied_to:
        return "reply"
    if text.startswith(command):
        return None if author_is_bot else "reply"
    return None


def parse_ambient_reply(text: str) -> str | None:
    """The model's PASS means 'not worth my voice' — stay silent."""
    return None if text.strip() == "PASS" else text


def ambient_candidate(text: str, last_seen: float | None, now: float) -> bool:
    """Cheap gate before any model call: first message after a long
    silence, or a real question to the room."""
    if last_seen is None or now - last_seen >= GREET_AFTER_SILENCE_S:
        return True
    return text.rstrip().endswith("?") and len(text) > 20


def ambient_allowed(
    last_ambient: float | None, last_author_is_me: bool, now: float
) -> bool:
    """Cooldown + no-two-in-a-row guard."""
    if last_author_is_me:
        return False
    if last_ambient is not None and now - last_ambient < AMBIENT_COOLDOWN_S:
        return False
    return True


def claim_ambient_reply(
    claims_dir, channel_id: int, message_id: int, owner: str
) -> bool:
    """Claim one message id for an ambient reply, across processes.

    Atomic create (O_CREAT | O_EXCL): the first bot to claim
    wins, the rest get FileExistsError and stay quiet. Returns
    True when this caller owns the claim. Any unexpected error
    fails OPEN (returns True) — a broken claims dir must never
    silence a bot; the claim is a courtesy, not a gate.
    """
    try:
        path = Path(claims_dir)
        path.mkdir(parents=True, exist_ok=True)
        claim = path / f"{channel_id}-{message_id}.claim"
        fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, f"{owner} {time.time()}\n".encode("utf-8"))
        finally:
            os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def prune_ambient_claims(
    claims_dir, now: float, ttl_s: float = AMBIENT_CLAIM_TTL_S
) -> None:
    """Best-effort expiry of stale ambient claims. Never raises."""
    try:
        path = Path(claims_dir)
        if not path.is_dir():
            return
        for claim in path.glob("*.claim"):
            try:
                if now - claim.stat().st_mtime > ttl_s:
                    claim.unlink()
            except OSError:
                continue
    except OSError:
        return


# Stop words (Darren, 2026-11-05 evening): "shut up" or "hush".
# Word-boundary match, case-insensitive, so "SHUT UP!", "please
# shut up" and "Hush." all count, while "shutup" and "stop" do not.
STOP_WORD_RE = re.compile(r"\b(?:shut\s+up|hush)\b", re.IGNORECASE)


def is_stop_word(text: str) -> bool:
    """True if a human message tells the bot to shut up."""
    return STOP_WORD_RE.search(text) is not None


def bot_chain_allowed(chain: int, limit: int = BOT_CHAIN_LIMIT) -> bool:
    """Free-up rule: bot-to-bot talk may continue while the chain
    is under the cap. A human message resets the chain to 0."""
    return chain < limit


# -- speaker attribution (2026-11-05 bot-to-bot fix) -----------------
# Live in #volvabard, 10:43-10:46 ET: Elara said "@ARCHETRON /
# You're quiet tonight..." and ARCHETRON answered "Start chatting
# with who?" — he was handed her words with no speaker attached,
# so he treated them as Darren's and asked for a name. Elara was
# handed Darren's "@ARCHETRON i want you to start chatting to
# @Elara" (which mentions BOTH bots) and thought she was being
# asked to talk to herself. Root cause, verified in this file:
# _reply_to stripped the mention and sent the bare text, and
# history was bare role/content turns with no speaker at all.
# Every message the model sees now carries its speaker, and the
# engine context carries who the bot is, who is speaking, and who
# was addressed. Nothing here guesses a name: unknown authors
# stay their display name, never a known person's name.


def speaker_for(author_id: int | None, display_name: str = "") -> str:
    """Name of the message author — known registry first."""
    return speaker_name(author_id, display_name)


def addressee_names(message, self_id: int | None) -> list[str]:
    """Names this message was addressed to, besides the bot itself.

    Mentions come from message.mentions AND message.raw_mentions:
    a payload can carry the "<@id>" markup in the content with an
    empty mentions array (live 2026-11-05, 18:44 ET — the gateway
    disconnect/resume just before it), and the addressees must
    still be known, or reply_addressee has nobody to answer but
    the speaker.
    """
    names: list[str] = []
    seen_ids: set[int] = set()
    for member in getattr(message, "mentions", []) or []:
        member_id = getattr(member, "id", None)
        if member_id is None:
            continue
        seen_ids.add(member_id)
        if member_id == self_id:
            continue
        name = speaker_for(
            member_id,
            getattr(member, "display_name", "")
            or getattr(member, "name", ""),
        )
        if name and name not in names:
            names.append(name)
    for member_id in getattr(message, "raw_mentions", []) or []:
        if member_id in seen_ids or member_id == self_id:
            continue
        seen_ids.add(member_id)
        name = speaker_for(member_id)
        if name and name not in names:
            names.append(name)
    return names


def addressed_to_other(message, self_id: int | None) -> bool:
    """True if a message is addressed to a specific other person.

    Swarm rule (Darren, 2026-11-11): a message addressed to
    someone else is theirs to answer — the bots stay out of
    ambient. Two signals: the message mentions someone besides
    the bot, or it replies to someone else's message. A reply
    to the author's own message does not count — that is a
    follow-up to themselves, not an addressee. A message
    addressed to nobody (plain room chatter, a question to the
    room) is NOT addressed to another — ambient may answer it.
    """
    if addressee_names(message, self_id):
        return True
    ref = getattr(message, "reference", None)
    resolved = getattr(ref, "resolved", None) if ref is not None else None
    author = getattr(resolved, "author", None) if resolved is not None else None
    author_id = getattr(author, "id", None)
    own_id = getattr(getattr(message, "author", None), "id", None)
    if (
        author_id is not None
        and author_id != self_id
        and author_id != own_id
    ):
        return True
    return False


def readable_text(text: str) -> str:
    """Turn "<@id>" forms in a message into "@Name" for known ids,
    so the model reads "@Elara" instead of an opaque number.
    Unknown ids are left exactly as they are — never invented."""
    def _replace(match: "re.Match[str]") -> str:
        person_id = int(match.group(1))
        entry = KNOWN_PERSONS.get(person_id)
        return f"@{entry[0]}" if entry is not None else match.group(0)

    return re.sub(r"<@!?(\d+)>", _replace, text)


def reply_addressee(
    speaker: str, addressees: list[str], prompt: str, self_name: str
) -> str | None:
    """Who this reply is TO — the person the reply must tag.

    Priority, live 2026-11-05, 11:05 ET: Darren wrote "Elara
    @ARCHETRON introduce yourselves..." and ARCHETRON answered
    "@ARCHETRON Elara, I am ARCHETRON..." — he tagged himself.
    1. Another person mentioned besides the bot (Darren tagging
       both bots: each bot answers the OTHER bot, not Darren and
       not itself). 2. A fellow bot speaking to it: the speaker
       IS the addressee — a third party named in passing in
       their message ("We both stayed when Darren called") is a
       reference, not who the reply is to. Live 2026-11-05,
       18:29 ET: ARCHETRON said that to Elara and she answered
       "@HACKASS — ARCHETRON, then plain talk it is." — the old
       order let the plain-named Darren outrank the speaker,
       and the wrong addressee then told the model to tag
       Darren AND forced the tag on in fix_reply_tags. Same
       slip 11:33/11:36 ET, and Caveman the same evening
       ("Darren called, so I stayed" -> @HACKASS, should have
       been @Elara). 3. A known person named in plain words in
       the prompt — for a HUMAN speaker, whose messages are
       usually instructions about someone else ("Elara
       introduce..." — Darren is speaking ABOUT Elara, not to
       himself). 4. The speaker, when they are a known person
       other than the bot. None otherwise.
    """
    known = {name for name, _who in KNOWN_PERSONS.values()}
    for name in addressees or []:
        if name and name != self_name:
            return name
    if speaker and speaker.lower() in BOT_NAMES and speaker != self_name:
        return speaker
    named = find_named_person(prompt, exclude=(self_name, speaker))
    if named:
        return named
    if speaker in known and speaker != self_name:
        return speaker
    return None


def fix_reply_tags(
    reply: str, self_name: str, addressee_name: str | None = None
) -> str:
    """Make a model reply safe to send: never tag itself, and tag
    the person it is answering.

    The model generates the leading tag — nothing in _send
    prepends one — and twice live (11:05 and 11:26 ET, 2026-11-05)
    it got it wrong: "@ARCHETRON Elara, I am ARCHETRON..." and
    "ARCHETRON: Hey Darren." The first is a self-tag, the second
    is the speaker attribution leaking into the output as a
    "NAME:" prefix. Both are stripped here, deterministically,
    before anything is sent. If the reply does not already open
    with the addressee's tag (or their plain name, which is
    turned into the tag), the tag is prepended. A bot never tags
    itself, even if the addressee argument is wrong: an
    addressee equal to self is treated as no addressee.
    """
    text = reply or ""
    self_id = KNOWN_MEMBERS.get(self_name.lower()) if self_name else None
    # Strip every self-tag, anywhere in the text.
    if self_id is not None:
        text = re.sub(r"<@!?" + str(self_id) + r">", "", text)
    if self_name:
        text = re.sub(
            r"(?<!\w)@" + re.escape(self_name) + r"(?!\w)",
            "", text, flags=re.IGNORECASE,
        )
    # Strip a leading self-name label: "ARCHETRON: ...",
    # "ARCHETRON — ...", "ARCHETRON - ...". The attribution meant
    # for the model must never leak into the output.
    if self_name:
        text = re.sub(
            r"^\s*" + re.escape(self_name) + r"\s*[:\-—]\s*",
            "", text, flags=re.IGNORECASE,
        )
    text = re.sub(r"\s+([,.])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    text = text.lstrip(" ,;:").strip()
    if not addressee_name or (
        self_name and addressee_name.lower() == self_name.lower()
    ):
        return text
    addressee_id = KNOWN_MEMBERS.get(addressee_name.lower())
    if addressee_id is not None and re.match(
        r"<@!?" + str(addressee_id) + r">", text
    ):
        return text
    if re.match(
        r"@" + re.escape(addressee_name) + r"(?!\w)",
        text, flags=re.IGNORECASE,
    ):
        return text
    # Reply already opens with the addressee's plain name
    # ("Elara, I am..."): tag that name instead of doubling it.
    match = re.match(
        r"(" + re.escape(addressee_name) + r")(?!\w)",
        text, flags=re.IGNORECASE,
    )
    if match:
        return "@" + addressee_name + text[match.end():]
    return f"@{addressee_name} " + text


def attributed_user_text(
    speaker: str, addressees: list[str], text: str
) -> str:
    """The message as the model sees it: speaker first, always."""
    if addressees:
        return f"{speaker} (to {', '.join(addressees)}): {text}"
    return f"{speaker}: {text}"


def attributed_history(history, self_name: str) -> list[dict]:
    """History turns with their speaker on the front, so a turn
    from Elara never reads as a turn from Darren. Turns recorded
    before this fix carry no speaker: assistant turns are the bot
    itself, user turns are "Someone" — never a guessed name."""
    out: list[dict] = []
    for turn in history or []:
        speaker = (turn.get("speaker") or "").strip()
        if not speaker:
            speaker = self_name if turn.get("role") == "assistant" else "Someone"
        out.append({"role": turn["role"], "content": f"{speaker}: {turn['content']}"})
    return out


class VolshiBot(discord.Client):
    def __init__(
        self, config: Config, persona: Persona, logger: logging.Logger,
        engines: EngineLoop | None = None,
    ) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        # Members intent is requested ALWAYS (2026-11-05): it is
        # decoupled from join greetings. The portal toggle is on for
        # both bots (Darren's report, 2026-11-05) — if it were ever
        # off, startup would crash with PrivilegedIntentsRequired,
        # which is the honest signal, not a silent empty member
        # cache. The intent feeds the member cache (guild.members
        # actually lists people, so "@Name" resolves to a real
        # mention) and the on_member_join event. Join greetings
        # themselves stay gated separately by config.join_greet
        # (AMBIENT_JOIN_GREET) inside on_member_join.
        intents.members = True
        super().__init__(intents=intents)
        self._config = config
        self._persona = persona
        self._log = logger
        self._limiter = RateLimiter()
        if engines is None:
            engines = EngineLoop(
                data_dir=config.data_dir / persona.slug
            )
            engines.boot()
        self._engines = engines
        self._history: dict[int, deque] = defaultdict(
            lambda: deque(maxlen=HISTORY_TURNS)
        )
        self._seed_history()
        self._last_seen: dict[tuple[int, int], float] = {}
        self._last_ambient: dict[int, float] = {}
        self._last_starter: dict[int, float] = {}
        self._last_message: dict[int, float] = {}
        self._last_author_is_me: dict[int, bool] = {}
        # Free-up rule: consecutive bot-to-bot replies per channel.
        # A human message resets the chain to 0.
        self._bot_chain: dict[int, int] = {}
        # Stop words: channel ids this bot is shushed in, until a
        # human speaks again. Per-process, per-channel — each bot
        # hears "shut up" / "hush" for itself.
        self._shushed: set[int] = set()
        self._ambient_channel_ids: set[int] = set()
        self._started_at = time.monotonic()
        self._exited = False

    def _seed_history(self) -> None:
        """Seed short-term history from the K-record (resume).

        The model still sees only the last 8 turns per channel —
        but after a restart those 8 come from the record, not from
        an empty memory.
        """
        channels = {
            turn.channel_id for turn in self._engines.katie.turns()
        }
        for channel_id in channels:
            for turn in self._engines.resume_turns(channel_id):
                self._history[channel_id].append(turn)

    # -- watchdog: gateway lifecycle + heartbeat ---------------------

    async def on_connect(self) -> None:
        self._log.info("connected to gateway")

    async def on_disconnect(self) -> None:
        # A disconnect is not a death: discord.py reconnects. But
        # it must be VISIBLE — the live bots died silently here.
        self._log.warning(
            "gateway disconnected — discord.py will reconnect; "
            "if no 'resumed' line follows, the process is stuck"
        )

    async def on_resumed(self) -> None:
        self._log.info("gateway session resumed")

    async def on_error(self, event: str, *args, **kwargs) -> None:
        # discord.py calls this for any unhandled event error.
        # Log it with a traceback — never swallow it.
        self._log.error(
            "discord event error in %s:\n%s",
            event, traceback.format_exc(),
        )

    @tasks.loop(minutes=HEARTBEAT_MINUTES)
    async def _heartbeat_loop(self) -> None:
        uptime_min = int((time.monotonic() - self._started_at) / 60)
        latency = self.latency
        # latency is NaN until the gateway connects — NaN != NaN.
        latency_ms = int(latency * 1000) if latency == latency else -1
        self._log.info(
            "heartbeat: connected guilds=%d latency_ms=%d uptime_min=%d "
            "persona=%s tick=%d",
            len(self.guilds), latency_ms, uptime_min,
            self._persona.name, self._engines.tempe.tick,
        )

    @_heartbeat_loop.before_loop
    async def _wait_heartbeat_ready(self) -> None:
        await self.wait_until_ready()

    async def close(self) -> None:
        """Clean stop: exit-append to the K-record, then close.

        Runs once per process. Ctrl+C in the PowerShell window
        reaches here through discord.py's shutdown path.
        """
        if not self._exited:
            self._exited = True
            try:
                record = self._engines.exit_append("clean shutdown")
                self._log.info(
                    "exit-append: session record %s k=%d kid=%s",
                    record.event_id, record.k_start, record.kid,
                )
            except Exception:
                self._log.error(
                    "exit-append failed:\n%s", traceback.format_exc()
                )
        await super().close()

    # -- lifecycle ----------------------------------------------------

    async def on_ready(self) -> None:
        self._log.info(
            "ready as %s id=%s persona=%s",
            self.user, self.user.id if self.user else "?",
            self._persona.name,
        )
        self._starter_loop.start()
        self._heartbeat_loop.start()

    async def on_member_join(self, member: discord.Member) -> None:
        # Join greetings are opt-in (config.join_greet /
        # AMBIENT_JOIN_GREET) and gated HERE — the Members intent
        # itself is requested always now, so this event triggers
        # whether or not greetings are on, and the flag is what
        # keeps them off.
        if not self._config.join_greet:
            return
        if member.bot:
            return
        channel = discord.utils.get(
            member.guild.text_channels, name="general"
        )
        if channel is None or channel.name not in self._config.ambient_channels:
            return
        now = time.monotonic()
        if not ambient_allowed(self._last_ambient.get(channel.id), False, now):
            return
        try:
            reply = await self._call_model(
                user_text=(
                    f"Someone new has just joined the server: "
                    f"{member.display_name}. Greet them, in your voice."
                ),
                system_prompt=self._persona.ambient_system_prompt,
            )
        except ModelError as exc:
            self._log.warning("ambient join-greet model error: %s", exc)
            return
        reply = parse_ambient_reply(reply)
        if reply is None:
            return
        await self._send(
            channel, reply[: self._persona.max_reply_chars],
            list(member.guild.members) + [member],
        )
        self._last_ambient[channel.id] = now
        self._last_author_is_me[channel.id] = True

    def _members_for(self, message: discord.Message) -> list:
        """Members the bot can see around this message: guild +
        channel members, anyone already mentioned in it, its author,
        and itself. Used only to resolve literal "@Name" text into
        real mentions — never to invent an ID for an unknown name."""
        seen: list = []
        guild = message.guild
        if guild is not None:
            seen.extend(getattr(guild, "members", []) or [])
        seen.extend(getattr(message.channel, "members", []) or [])
        seen.extend(getattr(message, "mentions", []) or [])
        seen.append(message.author)
        if self.user is not None:
            seen.append(self.user)
        return seen

    async def _wait_reply_delay(self, since: float | None = None) -> None:
        """Wait until at least REPLY_DELAY_S have passed since `since`.

        Single shared helper for the reply delay (Darren,
        2026-11-05): every reply waits at least 15 seconds from
        its triggering message before it is sent. `since` is
        time.monotonic() when the trigger arrived — the model
        call may already have taken part of that time, so the
        sleep is only the remainder. since=None means the
        decision was just made (a join greeting, a room starter):
        sleep the full 15 seconds.
        """
        if since is None:
            await asyncio.sleep(REPLY_DELAY_S)
            return
        remaining = REPLY_DELAY_S - (time.monotonic() - since)
        if remaining > 0:
            await asyncio.sleep(remaining)

    async def _send(
        self, channel, text: str, members, *, since: float | None = None
    ) -> bool:
        """Send a model reply with literal "@Name" resolved to a real
        "<@id>" mention where the name matches a guild member (or
        the KNOWN_MEMBERS fallback — the bots run without Members
        intent, so the member cache alone cannot be trusted), and
        with user mentions only (no @everyone / @here / roles).
        Logs which names resolved and which stayed plain, so a
        live test can be checked from the console log.
        Safety net (2026-11-05, 11:05/11:26 ET): a bot must never
        @ itself — any self-tag or leading self-name label still
        in the text is stripped here, whatever path produced it,
        before the mention resolver runs.
        The reply delay is enforced here, so every path that
        sends through _send waits at least 15 seconds from its
        trigger (or the full 15 seconds, when there was no
        trigger message). Returns False (and logs a traceback)
        if the send fails — a failed send must never take the
        bot down with it."""
        await self._wait_reply_delay(since)
        text = fix_reply_tags(text, self._persona.name, None)
        resolved, resolved_names, unresolved = resolve_mentions_with_report(
            text, members
        )
        if resolved_names:
            self._log.info(
                "mentions resolved: %s",
                ", ".join(f"@{name}" for name in resolved_names),
            )
        elif unresolved:
            self._log.info(
                "mentions left plain (no id known): %s",
                ", ".join(f"@{name}" for name in unresolved),
            )
        try:
            await channel.send(resolved, allowed_mentions=MENTIONS)
        except Exception:
            self._log.error(
                "send failed:\n%s", traceback.format_exc()
            )
            return False
        return True

    async def on_message(self, message: discord.Message) -> None:
        # Watchdog: nothing in here may raise out of on_message.
        # A dead handler used to mean a silent bot; now it means a
        # traceback in the log and the next message still works.
        try:
            await self._on_message(message)
        except Exception:
            self._log.error(
                "on_message failed for message %s:\n%s",
                getattr(message, "id", "?"), traceback.format_exc(),
            )

    async def _on_message(self, message: discord.Message) -> None:
        if self.user is not None and message.author.id == self.user.id:
            return
        if message.guild is None:
            return
        # Reply-delay clock starts here, when the trigger arrives.
        received = time.monotonic()
        text = message.content.strip()
        if not text:
            return
        # Stop words (Darren, 2026-11-05): a human saying "shut up"
        # or "hush" shushes this bot in this channel — no reply to
        # that message, and the bot-to-bot chain stops here. Only a
        # human can shush it; a bot saying it does nothing. Any
        # human speaking again afterwards lifts the shush.
        if not getattr(message.author, "bot", False):
            if is_stop_word(text):
                self._shushed.add(message.channel.id)
                self._bot_chain[message.channel.id] = BOT_CHAIN_LIMIT
                self._log.warning(
                    "shushed by human guild=%s channel=%s user=%s",
                    message.guild.id, message.channel.id,
                    message.author.id,
                )
                self._note_seen(message, text)
                return
            if message.channel.id in self._shushed:
                self._shushed.discard(message.channel.id)
                self._log.info(
                    "unshushed by human guild=%s channel=%s user=%s",
                    message.guild.id, message.channel.id,
                    message.author.id,
                )
            # A human speaking breaks any bot-to-bot chain in this channel.
            self._bot_chain[message.channel.id] = 0
        # Robust mention detection (2026-11-05, 18:44 ET hang):
        # Darren's "@Elara @ARCHETRON @Caveman Would you all like
        # to talk to each other?" arrived with no mention objects
        # — `self.user in message.mentions` was False on all three
        # bots, so the question fell through to ambient and the
        # 30-minute cooldown ate it, twice. Three independent
        # signals now count as a mention, so one missing payload
        # field can never silence a direct question again:
        # (1) the mention object, (2) the "<@id>" markup parsed
        # from the content (message.raw_mentions), (3) the literal
        # "@Name" text in the content.
        mentioned = self.user in message.mentions
        if not mentioned and self.user is not None:
            raw_mentions = getattr(message, "raw_mentions", []) or []
            if self.user.id in raw_mentions:
                mentioned = True
        name_mentioned = bool(
            re.search(
                r"(?<!\w)@" + re.escape(self._persona.name) + r"(?!\w)",
                text, flags=re.IGNORECASE,
            )
        )
        if name_mentioned and not mentioned:
            mentioned = True
            self._log.info(
                "mention text triggered reply (no mention object) "
                "guild=%s channel=%s user=%s",
                message.guild.id, message.channel.id, message.author.id,
            )
        replied_to = self._is_reply_to_me(message)
        is_command = text.startswith(self._persona.command) or text == "!help"
        kind = trigger_kind(
            text, mentioned, replied_to, message.author.bot,
            self._persona.command,
        )
        if kind is not None:
            if kind == "help":
                # Help is a canned reply, not a model reply, so it
                # bypasses _send — the delay is applied here.
                await self._wait_reply_delay(received)
                await message.channel.send(self._persona.help_text)
                self._note_seen(message, text)
                return
            recorded = await self._reply_to(
                message, text, is_command, mentioned, received
            )
            if not recorded:
                self._note_seen(message, text)
            return
        # No trigger: a literal "@Name" in the text already counts
        # as a mention above (2026-11-05, 18:44 ET hang), so
        # reaching here means the message named nobody — it goes
        # to ambient, where a real question still gets answered
        # even inside the cooldown (see _ambient).
        recorded = await self._ambient(message, text, received)
        if not recorded:
            self._note_seen(message, text)

    def _note_seen(self, message, text: str) -> None:
        """Remember a message the bot saw but did not answer.

        Root cause of the 2026-11-05, 11:26 ET Neeraj miss:
        history was only written in _record_exchange — only when
        the bot replied. Neeraj tagged ARCHETRON at 11:24, the
        bot did not answer that message, so nothing about Neeraj
        was in _history or the K-record, and two messages later
        ARCHETRON said "I don't see him yet." A seen message is
        a turn too: it goes into short-term history AND the
        K-record (trigger "seen"), so the next reply — in this
        thread or after a restart — can see who spoke.
        """
        speaker = speaker_for(
            message.author.id,
            getattr(message.author, "display_name", "")
            or getattr(message.author, "name", ""),
        )
        stamp = self._engines.tempe.stamp()
        content = readable_text(text)
        self._history[message.channel.id].append(
            {"role": "user", "content": content, "speaker": speaker,
             "day": stamp.absolute_day, "tick": stamp.tick}
        )
        self._engines.katie.register_turn(
            stamp=stamp,
            channel_id=message.channel.id,
            role="user",
            content=content,
            author_id=message.author.id,
            author_name=speaker,
            trigger="seen",
        )

    def _history_for(self, channel) -> list[dict]:
        """Short-term history for a channel — including its parent.

        A thread has a different channel id than its parent
        (#general), so history keyed by channel id alone keeps a
        thread blind to what was said in the room it came from.
        Merge the parent channel's recent turns in, ordered by
        day/tick, capped at the last 8. A plain channel has no
        parent and behaves exactly as before.
        """
        channel_id = getattr(channel, "id", 0)
        turns = list(self._history[channel_id])
        parent = getattr(channel, "parent", None)
        if parent is not None:
            turns = turns + list(self._history[getattr(parent, "id", 0)])
        turns.sort(key=lambda t: (t.get("day", 0), t.get("tick", 0)))
        return turns[-HISTORY_TURNS:]

    async def _reply_to(
        self, message: discord.Message, text: str, is_command: bool,
        mentioned: bool, received: float | None = None,
    ) -> bool:
        # Speaker first: who said this, and who it was addressed to.
        # The raw text carries "<@id>" forms — make them readable
        # ("@Elara") before stripping the bot's own address.
        speaker = speaker_for(
            message.author.id,
            getattr(message.author, "display_name", "")
            or getattr(message.author, "name", ""),
        )
        self_id = self.user.id if self.user is not None else None
        addressees = addressee_names(message, self_id)
        readable = readable_text(text)
        prompt = readable
        if is_command and text != "!help":
            prompt = readable[len(self._persona.command):].strip() or "Hello."
        elif mentioned:
            prompt = re.sub(
                r"@" + re.escape(self._persona.name) + r"(?!\w)",
                "", readable, count=1, flags=re.IGNORECASE,
            ).strip() or "Hello."
        if len(prompt) > MAX_MESSAGE_CHARS:
            # Deflection is a canned reply, not a model reply, so
            # it bypasses _send — the delay is applied here.
            await self._wait_reply_delay(received)
            await message.channel.send(self._persona.deflect_long_message)
            return False
        author_is_bot = getattr(message.author, "bot", False)
        channel_id = message.channel.id
        if author_is_bot and channel_id in self._shushed:
            self._log.warning(
                "reply dropped: shushed guild=%s channel=%s user=%s",
                message.guild.id, channel_id, message.author.id,
            )
            return False
        if author_is_bot:
            # Free-up rule: bot-to-bot replies bypass the 5-second
            # per-user limiter — that limiter was silently eating
            # fast bot replies and killing the chain after 3-4
            # passes. The chain cap is the guard instead.
            chain = self._bot_chain.get(channel_id, 0)
            if not bot_chain_allowed(chain):
                self._log.warning(
                    "reply dropped: bot chain cap reached guild=%s "
                    "channel=%s user=%s chain=%s limit=%s — "
                    "waiting for a human",
                    message.guild.id, channel_id, message.author.id,
                    chain, BOT_CHAIN_LIMIT,
                )
                return False
        elif not self._limiter.allow(message.author.id):
            self._log.warning(
                "reply dropped: rate limit guild=%s channel=%s "
                "user=%s (1 reply per 5s)",
                message.guild.id, channel_id, message.author.id,
            )
            return False
        reply, ctx = await self._generate(
            message, prompt, speaker=speaker, addressees=addressees
        )
        if reply is None:
            self._log.warning(
                "reply dropped: model error guild=%s channel=%s user=%s",
                message.guild.id, channel_id, message.author.id,
            )
            return False
        sent = await self._send(
            message.channel, reply, self._members_for(message),
            since=received,
        )
        if not sent:
            return False
        if author_is_bot:
            self._bot_chain[channel_id] = (
                self._bot_chain.get(channel_id, 0) + 1
            )
        self._record_exchange(
            message.channel.id, prompt, reply, ctx,
            author_name=self._persona.name, speaker=speaker,
        )
        self._last_author_is_me[message.channel.id] = True
        return True

    async def _ambient(
        self, message: discord.Message, text: str,
        received: float | None = None,
    ) -> bool:
        channel = message.channel
        name = getattr(channel, "name", None)
        if name is None or name.lower() not in self._config.ambient_channels:
            return False
        if message.author.bot:
            return False
        if channel.id in self._shushed:
            self._log.warning(
                "ambient reply dropped: shushed guild=%s channel=%s "
                "user=%s",
                message.guild.id, channel.id, message.author.id,
            )
            return False
        # Swarm rule (Darren, 2026-11-11): a message addressed
        # to someone else is theirs to answer. Kelly's "@HACKASS
        # i was outside cleaning my shed..." at 19:58 ET was
        # addressed to Darren, and all three bots answered it
        # anyway. Addressed messages never reach ambient.
        if addressed_to_other(
            message, self.user.id if self.user is not None else None
        ):
            self._log.info(
                "ambient reply dropped: addressed to someone else "
                "guild=%s channel=%s user=%s",
                message.guild.id, channel.id, message.author.id,
            )
            return False
        self._ambient_channel_ids.add(channel.id)
        now = time.monotonic()
        self._last_message[channel.id] = now
        self._last_author_is_me[channel.id] = False
        key = (channel.id, message.author.id)
        last_seen = self._last_seen.get(key)
        self._last_seen[key] = now
        if not ambient_candidate(text, last_seen, now):
            return False
        if not ambient_allowed(self._last_ambient.get(channel.id), False, now):
            # Cooldown must never eat a real question (2026-11-05,
            # 18:44 ET hang): Darren's "@Elara @ARCHETRON @Caveman
            # Would you all like to talk to each other?" was
            # dropped on the 30-minute cooldown, twice — someone
            # asking the room a question must not get silence
            # (Darren's rule, 2026-11-05). A question ends with
            # "?" — answer it even inside the cooldown. Anything
            # else is still dropped, and logged distinctly so the
            # two cases never look the same in the console again.
            if text.rstrip().endswith("?"):
                self._log.info(
                    "ambient question answered inside cooldown "
                    "guild=%s channel=%s user=%s",
                    message.guild.id, channel.id, message.author.id,
                )
            else:
                self._log.warning(
                    "ambient reply dropped: cooldown (not a question) "
                    "guild=%s channel=%s user=%s",
                    message.guild.id, channel.id, message.author.id,
                )
                return False
        if len(text) > MAX_MESSAGE_CHARS:
            return False
        speaker = speaker_for(
            message.author.id,
            getattr(message.author, "display_name", "")
            or getattr(message.author, "name", ""),
        )
        addressees = addressee_names(
            message, self.user.id if self.user is not None else None
        )
        reply, ctx = await self._generate(
            message, readable_text(text),
            speaker=speaker, addressees=addressees,
            system_prompt=self._persona.ambient_reply_prompt,
        )
        if reply is None:
            self._log.warning(
                "ambient reply dropped: model error guild=%s channel=%s user=%s",
                message.guild.id, channel.id, message.author.id,
            )
            return False
        # Swarm rule: one ambient reply per message across all
        # bots. The claim is taken only once a real reply exists
        # — a model error claims nothing, so another bot can
        # still answer. The claims dir is the SHARED data base,
        # not the per-persona dir: all three processes on the
        # box see the same claims. A message with no id cannot
        # be claimed — fail open and send, the claim is a
        # courtesy, not a gate.
        message_id = getattr(message, "id", None)
        if message_id is not None:
            claims_dir = Path(self._config.data_dir) / "ambient-claims"
            prune_ambient_claims(claims_dir, time.time())
            if not claim_ambient_reply(
                claims_dir, channel.id, message_id, self._persona.name
            ):
                self._log.info(
                    "ambient reply dropped: another bot answered "
                    "guild=%s channel=%s user=%s",
                    message.guild.id, channel.id, message.author.id,
                )
                return False
        sent = await self._send(
            channel, reply, self._members_for(message), since=received
        )
        if not sent:
            return False
        self._record_exchange(
            channel.id, text, reply, ctx, author_name=self._persona.name,
            speaker=speaker,
        )
        self._last_ambient[channel.id] = now
        self._last_author_is_me[channel.id] = True
        return True

    @tasks.loop(hours=1)
    async def _starter_loop(self) -> None:
        now = time.monotonic()
        for channel_id in list(self._ambient_channel_ids):
            if channel_id in self._shushed:
                continue
            last_msg = self._last_message.get(channel_id)
            if last_msg is None or now - last_msg < STARTER_AFTER_SILENCE_S:
                continue
            last_start = self._last_starter.get(channel_id)
            if last_start is not None and now - last_start < STARTER_COOLDOWN_S:
                continue
            channel = self.get_channel(channel_id)
            if channel is None:
                continue
            try:
                reply = await self._call_model(
                    user_text="The room has been quiet for hours.",
                    system_prompt=self._persona.ambient_opener_prompt,
                )
            except ModelError as exc:
                self._log.warning("ambient starter model error: %s", exc)
                continue
            self._last_starter[channel_id] = now
            reply = parse_ambient_reply(reply)
            if reply is None:
                continue
            guild = getattr(channel, "guild", None)
            await self._send(
                channel, reply[: self._persona.max_reply_chars],
                list(getattr(guild, "members", []) or []),
            )
            self._last_ambient[channel_id] = now
            self._last_author_is_me[channel.id] = True

    @_starter_loop.before_loop
    async def _wait_until_ready(self) -> None:
        await self.wait_until_ready()

    async def _call_model(
        self,
        *,
        user_text: str,
        history: list[dict] | None = None,
        system_prompt: str | None = None,
        engine_context: str | None = None,
    ) -> str:
        """One model reply, in the persona's own voice.

        One call. The cartridge's system_prompt is the voice —
        Caveman's says caveman, so the model answers caveman.
        No second call, no render step.
        """
        return await generate_reply(
            provider=self._config.model_provider,
            model=self._config.model_name,
            api_key=self._config.model_api_key,
            meta_url=self._config.meta_model_api_url,
            user_text=user_text,
            history=history,
            system_prompt=system_prompt,
            engine_context=engine_context,
        )

    async def _generate(
        self,
        message: discord.Message,
        prompt: str,
        speaker: str = "Someone",
        addressees: list[str] | None = None,
        system_prompt: str | None = None,
    ) -> tuple[str | None, EngineContext]:
        started = time.monotonic()
        # Who this reply is TO, decided before the model call so
        # the engine context can say it too: the other bot when
        # Darren tags both, the speaker when they talk to the bot
        # alone, a plain-named person in the prompt ("Elara
        # introduce...") when nobody was tagged. Never itself.
        addressee = reply_addressee(
            speaker, list(addressees or ()), prompt, self._persona.name
        )
        effective_addressees = list(addressees or ())
        if addressee and addressee not in effective_addressees:
            effective_addressees.append(addressee)
        # History with speakers on the front — a turn from Elara
        # must never read as a turn from Darren — and including
        # the parent channel when this is a thread, so a thread
        # is not blind to the room it came from.
        history = attributed_history(
            self._history_for(message.channel), self._persona.name
        )
        # ARCHE directs: run the message through the engines first.
        # TEMPE stamps, ERIE retrieves from the durable K-record,
        # KATIE registers the turn with a real KID, ELLE lists
        # derived lessons. The model call happens after the loop.
        # The speaker is the resolved name (Elara / Darren / ...),
        # so the record and the engine context both name them.
        ctx = self._engines.run(
            user_text=prompt,
            channel_id=message.channel.id,
            trigger="reply",
            author_id=message.author.id,
            author_name=speaker,
            self_name=self._persona.name,
            self_description=self._persona.description,
            addressee_names=tuple(effective_addressees),
        )
        try:
            reply = await self._call_model(
                user_text=attributed_user_text(
                    speaker, list(addressees or ()), prompt
                ),
                history=history,
                system_prompt=system_prompt or self._persona.system_prompt,
                engine_context=ctx.to_text(),
            )
        except ModelError as exc:
            self._log.warning(
                "model error guild=%s channel=%s user=%s provider=%s model=%s: %s",
                message.guild.id, message.channel.id, message.author.id,
                self._config.model_provider, self._config.model_name, exc,
            )
            return None, ctx
        reply = reply[: self._persona.max_reply_chars]
        # Deterministic tag fix (2026-11-05, 11:05/11:26 ET): the
        # model generated "@ARCHETRON Elara..." and "ARCHETRON:
        # Hey Darren." — a self-tag and a leaked speaker label.
        # Strip both, tag the actual addressee. _send strips
        # self-tags again as a safety net.
        reply = fix_reply_tags(reply, self._persona.name, addressee)
        self._log.info(
            "replied guild=%s channel=%s user=%s provider=%s model=%s "
            "event=%s kid=%s day=%d tick=%d reply_chars=%d latency_ms=%d",
            message.guild.id, message.channel.id, message.author.id,
            self._config.model_provider, self._config.model_name,
            ctx.record.event_id, ctx.record.kid,
            ctx.stamp.absolute_day, ctx.stamp.tick,
            len(reply), int((time.monotonic() - started) * 1000),
        )
        return reply, ctx

    def _record_exchange(
        self, channel_id: int, prompt: str, reply: str, ctx,
        author_name: str = "", speaker: str = "",
    ) -> None:
        # Short-term memory for the model (last 8 turns).
        self._remember(channel_id, prompt, reply, ctx, speaker=speaker)
        # Durable memory: the reply goes in the K-record, and ELLE
        # derives any new lesson from the exchange.
        new_lessons = self._engines.record_reply(
            channel_id=channel_id, reply=reply, ctx=ctx,
            author_name=author_name,
        )
        for lesson in new_lessons:
            self._log.info("elle derived lesson: %s", lesson)

    def _remember(
        self, channel_id: int, prompt: str, reply: str, ctx,
        speaker: str = "",
    ) -> None:
        # Remember this exchange with its TEMPE provenance AND its
        # speaker, so ERIE can retrieve it later with day + tick
        # attached and the model never reads Elara's words as
        # Darren's. A turn with no speaker stays "Someone".
        self._history[channel_id].append(
            {"role": "user", "content": prompt,
             "speaker": speaker or "Someone",
             "day": ctx.stamp.absolute_day, "tick": ctx.stamp.tick}
        )
        self._history[channel_id].append(
            {"role": "assistant", "content": reply,
             "speaker": self._persona.name,
             "day": ctx.stamp.absolute_day, "tick": ctx.stamp.tick}
        )

    def _is_reply_to_me(self, message: discord.Message) -> bool:
        ref = message.reference
        if ref is None or ref.resolved is None:
            return False
        resolved = ref.resolved
        author = getattr(resolved, "author", None)
        return author is not None and self.user is not None and author.id == self.user.id


# Backwards-compatible name: the live bot's class.
ArchetronBot = VolshiBot
