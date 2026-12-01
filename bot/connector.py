"""Audit UI connector: the bot loop over plain JSON HTTP.

python -m bot.connector

The Kiroween Audit UI (iamvolshi/kiroween-trifecta, audit-ui/) talks
to the loop through this connector. The contract is that repo's
docs/assembly-parts.md; the mapping decisions are in its
.kiro/specs/live-record-reads/notes.md. Eight calls, no auth, no
pagination:

    POST /chat                  one turn through the loop
    GET  /record/{account_id}   the record, grouped by subject
    GET  /lessons               ELLE's lessons
    POST /ask                   ERIE retrieval
    POST /curator/file          Curator files the record into subject folders
    POST /curator/ask           ERIE over Curator's folders only (no model)
    GET  /questions             ELLE's question folders, newest version each
    GET  /entries               the whole record, record order
    GET  /belief-pool?at=<ms>   entries live at that moment
    GET  /chain?kid=&subject=   one thing (KID N) and its regrades
    GET  /kidmap                every thing-KID: number -> tag
    GET  /models                the live register -> provider/model map
    GET  /health                ok + the served mask slug (hosting)

One entity, one mask, three voices (bot/masks.py): the connector loads
the Frankenstein cartridge (registers Book, Movie, Young Frankenstein)
and boots ONE loop on ONE shared data dir, DATA_DIR/entity. The register
is chosen per turn and picks only the voice and the model route; the
record, ELLE's lessons and the history are shared. The Elara and
ARCHETRON masks are cut from the connector (their cartridges stay for
the Discord bots). CARTRIDGE does not pick the connector's persona (the
Discord bot still uses it). A tampered record refuses to boot
(exit 3), as `python -m bot` does. Reads go through the loop's own
parsing (KatieKernel._load_chain, KatieRecord.from_line); this file
never reads the K-record itself. /chat runs EngineLoop.run ->
model.generate_reply with the cartridge system_prompt ->
EngineLoop.record_reply. HTTP only: no Discord, no ambient, no tags.

Limits, said plainly:
- /chat needs a persona: the mask's name, Frankenstein (400 otherwise,
  naming it). Elara and ARCHETRON are 400.
- Register (book / movie / young-frankenstein, required) picks the MODEL
  from config (config.register_route: Movie -> MOVIE_PROVIDER/MOVIE_MODEL,
  default meta Spark, independent of MODEL_PROVIDER; Book ->
  BOOK_PROVIDER, mercury or subq, no default; Young Frankenstein ->
  YOUNG_FRANKENSTEIN_PROVIDER/_MODEL, both required, no default) and
  the voice from the cartridge's register_prompts. Every /chat reply
  says which provider + model served it in served_by. A turn on an
  unconfigured register is refused (503) before anything is recorded;
  it never falls back to another register.
- POST /update is not served. The app's live adapter keeps its
  typed error for it.
- No reply links: the loop marks no spans in its replies.
- KID: every entry is a thing with its own KID, minted at its birth
  (katie.py, per-thing KIDs). The seam wants a number: the kernel's
  kidmap numbers thing-KIDs from 1 in birth order, and /kidmap serves
  that map (number -> tag) verbatim. The kernel's own KID is the
  recorder's identity and takes no number. A legacy line (written
  before per-thing KIDs, carrying the kernel's tag) is served as KID 0:
  no number was ever minted for it.

Loopback by default, public by opt-in (bot/hosting.py): CONNECTOR_HOST
(default 127.0.0.1) is the bind address, PORT (else CONNECTOR_PORT, else
8787) the port. Bound to loopback, only loopback Host headers are served;
bound publicly (0.0.0.0, e.g. on Render), any Host is. Either way, a
request carrying an Origin header is served
only when that origin is a loopback page (http://127.0.0.1:<port> or
http://localhost:<port>) or listed in CONNECTOR_ALLOW_ORIGINS
(comma-separated); any other web page gets HTTP 403, so a page open in
the browser cannot spend model credits or read the record. Requests
with no Origin (curl, scripts) are served. One lock covers every call,
so reads wait while a /chat model call runs.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, unquote, urlsplit

from .config import ConfigError, Route, load_dotenv, REGISTERS
from .engines import EngineLoop
from .engines import curator
from .curator_worker import CuratorWorker
from .elle_worker import STATE_FILE as ELLE_STATE_FILE, ElleWorker
from .record_store import RecordMirror, restore as restore_record, store_from_env
from .engines.erie import ErieResult
from .engines.katie import FOLDER_PREFIX, KIDMAP_FILE, SUBJECT_REGRADE, KatieError, KatieRecord
from .engines.curator_cases import pointers as curator_pointers
from .persona import Persona
from . import hosting
from . import masks as mask_seam

# How a register is named in an error a person reads.
REGISTER_LABELS = {"book": "Book", "movie": "Movie", "young-frankenstein": "Young Frankenstein"}

# The number served for a legacy line that has no thing-KID (KID note above).
LEGACY_KID = 0
# The loop keys turns by channel; HTTP turns go in this one.
CONNECTOR_CHANNEL_ID = 1
# Who the loop records as the speaker of an HTTP turn.
CONNECTOR_SPEAKER = "Audit UI"
_LOOPBACK_ORIGIN = re.compile(r"http://(127\.0\.0\.1|localhost)(:\d{1,5})?")
# Largest request body read; a /chat or /ask body is a few hundred bytes.
MAX_BODY_BYTES = 1_000_000

# reply_fn(route, user_text, history, system_prompt, engine_context) -> reply
ReplyFn = Callable[[Route, str, list, str, str], str]
# resolve(mask, register or None) -> Route; raises ConfigError
Resolver = Callable[[Persona, str | None], Route]
default_resolve: Resolver = mask_seam.mask_route


class ConnectorError(Exception):
    """A refused request: HTTP status plus a JSON body."""

    def __init__(self, status: int, error: str, **extra: object) -> None:
        super().__init__(error)
        self.status = status
        self.body = {"error": error, **extra}


def _iso(unix_seconds: int) -> str:
    return (
        datetime.fromtimestamp(int(unix_seconds), tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def map_entry(record: KatieRecord, kid_number: int | None) -> dict:
    """One loop KatieRecord as one seam Entry (mapping table, notes.md).

    `kid_number` is the record's thing-KID number from the kernel's
    kidmap (None: a legacy line, served as LEGACY_KID).
    """
    return {
        "id": record.event_id,
        "kid": LEGACY_KID if kid_number is None else kid_number,
        "subject": record.subject,
        "state": record.state,
        "authority": record.authority,
        "pool": "0",
        "k_start": _iso(record.tek_t),
        "t_time": _iso(record.tek_t),
        "e_time": "",  # the loop records no event time (tek_e is 0)
        "k_time": "",  # the loop never closes an interval (k_end None)
        # Display text: joined with ", ". Not reversible if an item
        # holds a comma; turns carry one item.
        "evidence": ", ".join(str(e) for e in (record.evidence or [])),
        "reason": record.reason,
        "prev_hash": record.prev_hash,
        # Which persona voice spoke this turn ("" = none: user turns, sources).
        "register": record.register,
        # A Curator folder only: the event ids its case file points at, so a
        # reader can count and open them (the content itself is not served).
        **({"case_file": curator_pointers(record.content)}
           if record.subject.startswith(FOLDER_PREFIX) else {}),
    }


def is_live_at(record: KatieRecord, at_ms: int) -> bool:
    """k_start <= M < k_end, null k_end = still live.

    The loop's k_start is an ordinal, so the start TIME is tek_t
    (the second the entry entered the record). k_end is always None
    in the loop (never closed), so there is no end bound to apply.
    If the loop ever closes intervals, k_end needs its own time
    mapping first: it is an ordinal, not epoch ms.
    """
    return record.tek_t * 1000 <= at_ms


def _is_echo(reply: str, message: str) -> bool:
    """The reply is the user's own message handed back: same words,
    ignoring case, spacing, and edge punctuation."""
    def norm(text: str) -> str:
        return " ".join(text.casefold().split()).strip(" .!?,;:\"'")
    r, m = norm(reply), norm(message)
    return bool(m) and r == m


def ask_result(question: str, erie: ErieResult) -> dict:
    """An ERIE result as a seam AskResult."""
    hits = erie.hits if erie.found else []
    return {
        "question": question,
        "state": "found" if hits else "not_found",
        "text": hits[0].text if hits else "",
        "provenance": [
            {
                "source": f"K-record day {h.day} tick {h.tick}, "
                f"{h.author_name or 'unknown speaker'}",
                "content": h.event_id,
                "excerpt": h.text[:200],
            }
            for h in hits
        ],
    }


@dataclass
class Connector:
    """The calls, over one shared loop and its masks. Not thread-safe
    by itself: the HTTP server holds `lock` around every call."""

    masks: tuple[Persona, ...]
    loop: EngineLoop
    reply_fn: ReplyFn
    resolve: Resolver = default_resolve
    # Re-entrant: chat() takes it itself, so a direct call (not through
    # handle) still never writes beside the Curator's thread.
    lock: threading.RLock = field(default_factory=threading.RLock)
    # Curator's judge for what counting cannot settle (the NIM_MODEL chat model); None: GREY stands.
    curator_judge: object | None = None
    # The Curator files on his own thread; a reply never waits for him.
    curator: CuratorWorker = field(init=False, repr=False)

    # The record's durable copy (record_store); None: local files only.
    mirror: RecordMirror | None = None
    # ELLE's background worker (elle_worker); None: she works on turns only.
    elle_worker: ElleWorker | None = None

    def __post_init__(self) -> None:
        self.curator = CuratorWorker(self.loop, self.lock, judge=self.curator_judge)
        self.curator.on_filed = self._mirror

    def _mirror(self) -> None:
        if self.mirror is not None:
            self.mirror.request()

    @property
    def kid_tag(self) -> str:
        assert self.loop.katie.kid is not None
        return self.loop.katie.kid.tag

    def mask(self, name: object) -> Persona:
        """The mask named in a /chat body. 400 when missing or unknown."""
        names = [m.name for m in self.masks]
        if not isinstance(name, str) or not name.strip():
            raise ConnectorError(
                400, f"POST /chat needs a 'persona': one of {', '.join(names)}",
                known_personas=names,
            )
        found = next((m for m in self.masks if m.name == name), None)
        if found is None:
            raise ConnectorError(
                400, f"persona {name!r} is not a mask: the masks are {', '.join(names)}",
                known_personas=names,
            )
        return found

    @property
    def slugs(self) -> list[str]:
        return [m.slug for m in self.masks]

    # -- record reads ------------------------------------------------

    def _map(self, record: KatieRecord) -> dict:
        return map_entry(record, self.loop.katie.kid_number(record.kid))

    def _kid_of(self, record: KatieRecord) -> int:
        number = self.loop.katie.kid_number(record.kid)
        return LEGACY_KID if number is None else number

    def entries(self) -> list[dict]:
        return [self._map(r) for r in self.loop.katie.entries()]

    def belief_pool(self, at_ms: int) -> list[dict]:
        return [
            self._map(r) for r in self.loop.katie.entries()
            if is_live_at(r, at_ms)
        ]

    def chain(self, kid: int, subject: str) -> list[dict]:
        """Thing KID `kid` (when its subject is `subject`), then the
        regrades that directly supersede it, record order. A regrade of
        a regrade is that regrade's own chain (one hop per call).
        KID 0 (legacy lines, no thing-KID) is that subject's legacy lines."""
        self._known_kid(kid)
        entries = self.loop.katie.entries()
        if kid == LEGACY_KID:
            return [
                self._map(r) for r in entries
                if r.subject == subject and self.loop.katie.kid_number(r.kid) is None
            ]
        tag = self.loop.katie.kidmap()[kid]
        thing = next((r for r in entries if r.kid == tag), None)
        if thing is None or thing.subject != subject:
            return []
        return [self._map(thing)] + [
            self._map(r) for r in entries if r.supersedes == thing.event_id
            and r.subject == SUBJECT_REGRADE
        ]

    def kidmap(self) -> dict:
        return {str(n): tag for n, tag in self.loop.katie.kidmap().items()}

    def record(self, account_id: str) -> dict:
        # One shared record: every mask's account reads the same one.
        if account_id not in self.slugs:
            raise ConnectorError(
                404,
                f"no record for account {account_id!r}: this connector "
                f"serves the shared record for {', '.join(self.slugs)}",
                served_accounts=self.slugs,
            )
        fields: dict[str, list[dict]] = {}
        for r in self.loop.katie.entries():
            fields.setdefault(r.subject, []).append(self._map(r))
        return {"account_id": account_id, "fields": fields}

    def _known_kid(self, kid: int) -> None:
        known = len(self.loop.katie.kidmap())
        if kid == LEGACY_KID and any(
            self.loop.katie.kid_number(r.kid) is None for r in self.loop.katie.entries()
        ):
            return
        if not 1 <= kid <= known:
            raise ConnectorError(
                404,
                f"no KID {kid}: this record's thing-KIDs are 1-{known}"
                if known else f"no KID {kid}: this record has no thing-KIDs yet",
                known_kids=known,
            )

    # -- lessons -----------------------------------------------------

    def _lesson_sources(self) -> dict[str, str]:
        """Lesson text (lowercased) -> the log line's `source`."""
        path = self.loop.data_dir / "elle-lessons.jsonl"
        sources: dict[str, str] = {}
        if not path.is_file():
            return sources
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            text = str(row.get("text", "")).lower()
            if text and text not in sources:
                sources[text] = str(row.get("source", "") or "")
        return sources

    def lessons(self) -> list[dict]:
        sources = self._lesson_sources()
        out = []
        for index, text in enumerate(self.loop.elle.lessons(), start=1):
            source = sources.get(text.lower(), "")
            out.append(
                {
                    "event_id": f"elle-{index}",
                    "event_type": source or "derived",
                    "detail": text,
                    # The loop's lesson is one sentence; the derivation
                    # rule's name is already in event_type.
                    "rule": None,
                    "subject": None,
                    # The loop injects every lesson into every prompt.
                    "status": "promoted",
                }
            )
        return out

    def questions(self) -> dict:
        """ELLE's question folders, from the record: each one's newest version.

        The state is the model's word from its own section, or None; it is
        never filled in here. `reasoning` is the last sectioned request as
        the model received it (the sections, not the model's reply).
        """
        from .engines import elle_questions

        out = []
        for q in elle_questions.questions_in(self.loop.katie):
            rec = q.record
            out.append({
                "kid": self.loop.katie.kid_number(rec.kid) if rec else None,
                "event_id": rec.event_id if rec else "",
                "subject": rec.subject if rec else "",
                "question": q.question,
                "state": q.state,
                "source": q.source,
                "rule": q.rule,
                "observations": q.material["observations"],
                "concerns": q.material["concerns"],
                "scratch": q.material["scratch"],
                "ideas": q.material["ideas"],
                "open": q.closed is None,
                "closed": q.closed,
                "versions": q.versions,
            })
        return {"questions": out, "reasoning": self.loop.last_reasoning}

    def _lesson(self, text: str) -> dict | None:
        return next((l for l in self.lessons() if l["detail"] == text), None)

    # -- ask + chat --------------------------------------------------

    def ask(self, body: dict) -> dict:
        question = body.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ConnectorError(400, "POST /ask needs a non-empty string 'question'")
        erie = self.loop.erie.retrieve(pool=self.loop._pool(), query=question)
        return ask_result(question, erie)

    # -- Curator: a tool, not a persona (no /chat, no model, no register) --

    def curator_file(self) -> dict:
        """File the user's subjects now; an unchanged folder is skipped.

        Takes the lock only for its fast phases (curator_worker): never
        call it holding the lock. /chat does not call it; it asks the
        Curator's thread instead."""
        report = self.curator.file_now()
        self._mirror()
        return {
            "filed": sum(1 for f in report if f.action == "filed"),
            "refiled": sum(1 for f in report if f.action == "refiled"),
            "skipped": sum(1 for f in report if f.action == "skipped"),
            "folders": [
                {"subject": f.subject, "kid": f.kid, "event_id": f.event_id, "action": f.action,
                 "status": f.status, "shade": f.shade}
                for f in report
            ],
        }

    def curator_ask(self, body: dict) -> dict:
        """A deterministic ERIE query over Curator's catalog, nothing else."""
        question = body.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ConnectorError(400, "POST /curator/ask needs a non-empty string 'question'")
        erie = self.loop.erie.retrieve(pool=curator.catalog_pool(self.loop.katie), query=question)
        return {"found": erie.found, **ask_result(question, erie)}

    def chat(self, body: dict) -> dict:
        with self.lock:
            return self._chat(body)

    def _chat(self, body: dict) -> dict:
        message = body.get("message")
        if not isinstance(message, str) or not message.strip():
            raise ConnectorError(400, "POST /chat needs a non-empty string 'message'")
        mask = self.mask(body.get("persona"))
        register = body.get("register")
        if mask.register_prompts:
            if register not in REGISTERS:
                raise ConnectorError(
                    400, f"{mask.name} needs register {' or '.join(REGISTERS)}, got {register!r}"
                )
        elif register is not None:
            raise ConnectorError(
                400, f"register is {', '.join(m.name for m in self.masks if m.register_prompts)} only; "
                f"{mask.name} has none"
            )
        # Resolve the route BEFORE the loop runs: an unconfigured mask
        # or register records nothing and never falls back to another.
        try:
            route = self.resolve(mask, register)
        except ConfigError as exc:
            label = REGISTER_LABELS.get(register, register) if register else mask.name
            what = f"{label} is not configured"
            raise ConnectorError(
                503, f"{what}: {exc}", persona=mask.name, register=register, missing_config=str(exc),
            ) from None
        voice = mask.voice_for(register)
        # No transcript to the model (Darren, Nov 29): the model gets
        # only the engine block: ERIE's retrieved hits, with
        # provenance and each voice named, never the raw turns. The
        # transcript is how one voice echoed another's words as its
        # own. The record still holds every turn; ERIE is how the
        # model reads it.
        ctx = self.loop.run(
            user_text=message,
            channel_id=CONNECTOR_CHANNEL_ID,
            trigger="connector",
            author_name=CONNECTOR_SPEAKER,
            self_name=mask.name,
            self_description=mask.description,
            # The voice's own biography rides ERIE's pool, no other's.
            register=register,
        )
        try:
            reply = self.reply_fn(route, message, [], voice, ctx.to_text())
        except Exception as exc:  # the model call failed
            # The user turn is already recorded, as in the bot on a
            # ModelError. The detail goes to the log, not the reply:
            # provider error text can carry request details.
            logging.getLogger("connector").warning("model call failed: %s", exc)
            raise ConnectorError(
                502, "model call failed (see the connector log); "
                "the message was recorded, no reply was"
            ) from exc
        if _is_echo(reply, message):
            # A voice that hands the user's own words back has not
            # answered (Mercury did this live, Dec 1). One retry with
            # the echo named; a second echo stands rather than an
            # error, and the log says so.
            logging.getLogger("connector").warning(
                "reply echoed the user's message; retrying once")
            try:
                retry = self.reply_fn(
                    route, message, [], voice,
                    ctx.to_text() + "\n\nYour previous draft repeated the "
                    "user's message word for word. Answer in your own "
                    "voice; do not repeat their words.")
                if not _is_echo(retry, message):
                    reply = retry
            except Exception as exc:
                logging.getLogger("connector").warning(
                    "echo retry failed: %s", exc)
        reply = reply[: mask.max_reply_chars]
        lessons_in_prompt = list(ctx.lessons)
        new_lessons = self.loop.record_reply(
            channel_id=CONNECTOR_CHANNEL_ID, reply=reply, ctx=ctx,
            author_name=mask.name, register=register or "",
        )
        reply_record = self.loop.katie.entries()[-1]
        # Curator watches the interaction: he files after the turn, on his
        # own thread, so the reply never waits for him (Darren, Nov 23).
        self.curator.request()
        self._mirror()
        all_lessons = self.lessons()
        injected = [l for l in all_lessons if l["detail"] in lessons_in_prompt]
        # ELLE's question work this turn: present on every turn, even when
        # every list is empty, so the turn can show she ran her turn.
        elle_work = self.loop.last_question_work
        if elle_work is None:
            elle_work = {"opened": [], "closed": [], "reasoned": 0, "changed": []}
        if self.elle_worker is not None:
            # What she did on her own since the last turn rides this turn's
            # report (same shape); the marker moves past this turn's entries.
            bg = self.elle_worker.take()
            elle_work = {
                "opened": bg["opened"] + elle_work["opened"],
                "closed": bg["closed"] + elle_work["closed"],
                "reasoned": bg["reasoned"] + elle_work["reasoned"],
                "changed": bg["changed"] + elle_work["changed"],
            }
            self.elle_worker.mark()
        return {
            "message": message,
            # The provider + model that actually served this turn.
            "served_by": route.public(),
            "known": True,
            "step": None,
            "total_steps": 0,
            "engines": {
                "arche": {"reply": reply},
                "erie": ask_result(message, ctx.erie),
                # The ERIE section exactly as it went into the model. Only
                # this part of the prompt is ever returned.
                "erie_injection": ctx.erie_text(),
                # The loop has no candidate stage: a derived lesson is in
                # every later prompt at once, so it is reported as
                # promoted on the turn that derived it, never as held.
                "elle": None,
                "elle_promoted": self._lesson(new_lessons[0]) if new_lessons else None,
                "lessons_in_prompt": {
                    "subjects": [],
                    "injected": injected,
                    "held": [],
                },
                "elle_work": elle_work,
                "katie": [
                    {
                        "kid": self._kid_of(r),
                        "subject": r.subject,
                        "entry_id": r.event_id,
                        "seated": True,
                        # The entry's evidence rides the turn, so the feed
                        # row never waits on a record read to name it.
                        "evidence": ", ".join(str(e) for e in (r.evidence or [])),
                    }
                    for r in (ctx.record, reply_record)
                ],
            },
        }

    def models(self) -> dict:
        """The live mask / register -> provider/model map, from config.
        `registers` and `register_voices` are the register mask's
        (Frankenstein). An unconfigured register reports its error,
        never a key."""
        def safe(fn) -> dict:
            try:
                return fn().public()
            except ConfigError as exc:
                return {"error": str(exc)}

        reg_mask = next((m for m in self.masks if m.register_prompts), None)
        return {
            "persona": "entity",
            "personas": [m.name for m in self.masks],
            "default": safe(mask_seam.loop_default_route),
            "registers": {
                r: safe(lambda r=r: self.resolve(reg_mask, r)) if reg_mask else {"error": "no register mask"}
                for r in REGISTERS
            },
            "register_voices": [name for name, _ in reg_mask.register_prompts] if reg_mask else [],
        }

    # -- routing -----------------------------------------------------

    def handle(self, method: str, raw_path: str, body: dict | None) -> object:
        """Route one request. Returns the JSON body or raises
        ConnectorError."""
        parts = urlsplit(raw_path)
        path = parts.path.rstrip("/") or "/"
        if method == "GET" and path == "/health":
            # Outside the lock: a health check must answer during a
            # model call. No secrets, no model names, no record data.
            return {"ok": True, "personas": self.slugs}
        query = parse_qs(parts.query)
        if method == "POST" and path == "/curator/file":
            # Outside the lock: the Curator holds it only for his fast
            # phases, so chat goes on while his judge thinks.
            return self.curator_file()
        with self.lock:
            if method == "GET":
                if path == "/entries":
                    return self.entries()
                if path == "/belief-pool":
                    at = (query.get("at") or [""])[0]
                    try:
                        at_ms = int(at)
                    except ValueError:
                        raise ConnectorError(
                            400, "GET /belief-pool needs ?at=<epoch ms>"
                        ) from None
                    return self.belief_pool(at_ms)
                if path == "/chain":
                    kid = (query.get("kid") or [""])[0]
                    subject = (query.get("subject") or [None])[0]
                    try:
                        kid_n = int(kid)
                    except ValueError:
                        raise ConnectorError(
                            400, "GET /chain needs ?kid=<number>&subject=<subject>"
                        ) from None
                    if subject is None:
                        raise ConnectorError(
                            400, "GET /chain needs ?kid=<number>&subject=<subject>"
                        )
                    return self.chain(kid_n, subject)
                if path == "/models":
                    return self.models()
                if path == "/kidmap":
                    return self.kidmap()
                if path == "/lessons":
                    return self.lessons()
                if path == "/questions":
                    return self.questions()
                if path.startswith("/record/"):
                    return self.record(unquote(path[len("/record/"):]))
            if method == "POST":
                if path == "/chat":
                    return self.chat(body or {})
                if path == "/ask":
                    return self.ask(body or {})
                if path == "/curator/ask":
                    return self.curator_ask(body or {})
        raise ConnectorError(
            404, f"{method} {path} is not a connector call "
            "(see docs/assembly-parts.md in kiroween-trifecta)"
        )


def allowed_origins() -> tuple[str, ...]:
    """Extra browser origins allowed besides loopback pages."""
    return tuple(
        o.strip().rstrip("/") for o in
        os.environ.get("CONNECTOR_ALLOW_ORIGINS", "").split(",") if o.strip()
    )


def origin_allowed(origin: str | None) -> bool:
    """No Origin (not a browser page) or a loopback / listed one."""
    if origin is None:
        return True
    return bool(_LOOPBACK_ORIGIN.fullmatch(origin)) or origin in allowed_origins()


def make_handler(
    connector: Connector, bound_to: str = hosting.DEFAULT_HOST,
) -> type[BaseHTTPRequestHandler]:
    """`bound_to` is the address the server listens on; it picks the
    Host rule (hosting.host_allowed)."""
    class Handler(BaseHTTPRequestHandler):
        server_version = "audit-connector/1"

        def _cors(self) -> None:
            origin = self.headers.get("Origin")
            if origin is not None and origin_allowed(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")

        def _send(self, status: int, payload: object, head: bool = False) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._cors()
            self.end_headers()
            if not head:
                self.wfile.write(data)

        def _run(self, method: str, head: bool = False) -> None:
            if not hosting.host_allowed(self.headers.get("Host"), bound_to):
                self._send(403, {"error": "host not allowed: call the connector at 127.0.0.1 or localhost"}, head)
                return
            if not origin_allowed(self.headers.get("Origin")):
                self._send(403, {"error": "origin not allowed: the connector serves loopback pages "
                                 "and CONNECTOR_ALLOW_ORIGINS only"}, head)
                return
            body = None
            if method == "POST":
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if length < 0:
                    self._send(400, {"error": "bad Content-Length"}, head)
                    return
                if length > MAX_BODY_BYTES:
                    self._send(413, {"error": f"request body over {MAX_BODY_BYTES} bytes"}, head)
                    return
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except ValueError:
                    self._send(400, {"error": "request body is not JSON"}, head)
                    return
                if not isinstance(body, dict):
                    self._send(400, {"error": "request body must be a JSON object"}, head)
                    return
            try:
                self._send(200, connector.handle(method, self.path, body), head)
            except ConnectorError as exc:
                self._send(exc.status, exc.body, head)
            except Exception:  # a bug: still answer in words
                logging.getLogger("connector").exception("connector failed")
                self._send(500, {"error": "connector failed (see the connector log)"}, head)

        def do_GET(self) -> None:  # noqa: N802
            self._run("GET")

        def do_HEAD(self) -> None:  # noqa: N802
            # Health probes ask with HEAD; answer as GET would, body
            # withheld, instead of the base class's 501.
            self._run("GET", head=True)

        def do_POST(self) -> None:  # noqa: N802
            self._run("POST")

        def do_OPTIONS(self) -> None:  # noqa: N802  (CORS preflight)
            if not hosting.host_allowed(self.headers.get("Host"), bound_to) or not origin_allowed(self.headers.get("Origin")):
                self._send(403, {"error": "origin not allowed"})
                return
            self.send_response(204)
            self._cors()
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "content-type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, fmt: str, *args: object) -> None:
            logging.getLogger("connector").info(fmt, *args)

    return Handler


def model_reply_fn() -> ReplyFn:
    """The real model call: model.generate_reply on the turn's route,
    through the one sync bridge (model.sync_reply_fn)."""
    from .model import sync_reply_fn

    return sync_reply_fn()


# The novel seed (scripts/ingest_frankenstein.py): copied into an empty
# live data dir on boot. The record files must travel together; the tick
# file keeps TEMPE moving forward past the seeded chapters.
# Seconds the record stays still before ELLE's background pass runs.
ELLE_DEBOUNCE_S = 5.0
SEED_DIR = Path(__file__).resolve().parent.parent / "seeds" / "frankenstein"
SEED_FILES = ("k-record.jsonl", "katie-state.json", "tempe-state.json", KIDMAP_FILE)
# Carried by the record mirror and brought back by restore, but NOT a seed
# file: seed_live_record requires only SEED_FILES, so a seed with no lessons
# log still seeds, and a missing log at boot is an empty pile (OCME-016-hack).
MIRROR_ONLY_FILES = ("elle-lessons.jsonl", ELLE_STATE_FILE)
MIRRORED_FILES = SEED_FILES + MIRROR_ONLY_FILES


def seed_live_record(data_dir: Path, seed_dir: Path = SEED_DIR) -> bool:
    """Copy the seed in when the live record is missing. True if copied.

    A live record is never overwritten. A partial seed copies nothing.
    """
    if (data_dir / "k-record.jsonl").exists():
        return False
    if not all((seed_dir / name).is_file() for name in SEED_FILES):
        return False
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in SEED_FILES:
        shutil.copyfile(seed_dir / name, data_dir / name)
    return True


def boot_connector(
    masks: Persona | tuple[Persona, ...] | list[Persona], data_dir: Path, reply_fn: ReplyFn,
    logger: logging.Logger | None = None,
    resolve: Resolver = default_resolve,
    elle_judge: Callable[[str, str], str] | None = None,
    elle_reasoner: Callable[[str], str] | None = None,
    curator_judge: object | None = None,
    record_store: object | None = None,
    elle_debounce_s: float | None = None,
) -> Connector:
    """Boot ONE loop on `data_dir` for all `masks`. The loop holds no
    voice. `elle_judge` judges ELLE's lesson candidates (None: rules-only).
    `record_store` keeps a durable copy of the record files (record_store).
    `elle_debounce_s` starts ELLE's background worker (None: no worker).
    Raises KatieError on a tampered record: fail closed."""
    masks = (masks,) if isinstance(masks, Persona) else tuple(masks)
    log = logger or logging.getLogger("connector")
    loop = EngineLoop(data_dir=data_dir, elle_judge=elle_judge, elle_reasoner=elle_reasoner)
    resume = loop.boot()
    log.info(
        "entity boot: masks=%s kid=%s turns=%d lessons=%d chain=%s",
        ",".join(m.name for m in masks), resume.kid, resume.turns_total,
        len(resume.lessons), resume.chain_detail,
    )
    connector = Connector(masks=masks, loop=loop, reply_fn=reply_fn, resolve=resolve,
                          curator_judge=curator_judge)
    if record_store is not None:
        connector.mirror = RecordMirror(data_dir, record_store, connector.lock, MIRRORED_FILES)
    # Curator files the user's subjects once the record is in: the seed is
    # corpus, never a subject, so a fresh boot files no folder.
    filed = connector.curator_file()
    log.info("curator boot: filed=%d refiled=%d skipped=%d",
             filed["filed"], filed["refiled"], filed["skipped"])
    if elle_debounce_s is not None:
        with connector.lock:
            connector.elle_worker = ElleWorker(loop, connector.lock, debounce_s=elle_debounce_s)
        connector.elle_worker.on_pass = connector._mirror
        connector.elle_worker.start()
    return connector


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logger = logging.getLogger("connector")
    base = Path(__file__).resolve().parent.parent
    load_dotenv(base / ".env")
    # The served mask (Frankenstein); CARTRIDGE is not read here (the Discord bot uses it).
    try:
        masks = mask_seam.load_masks(base / "cartridges")
    except (OSError, ValueError) as exc:
        print(f"cartridge error: {exc}", file=sys.stderr)
        return 2
    base_dir = Path(os.environ.get("DATA_DIR", "data"))
    data_dir = base_dir / mask_seam.ENTITY_DIR
    # Records from before the shared entity (one dir per persona) are not
    # loaded: say so once, never silently start empty over them.
    if not (data_dir / "k-record.jsonl").is_file():
        old = [s for s in mask_seam.LEGACY_SLUGS if (base_dir / s / "k-record.jsonl").is_file()]
        if old:
            print(
                f"warning: {', '.join(str(base_dir / s) for s in old)} hold per-persona "
                f"records that the shared entity ({data_dir}) does not load",
                file=sys.stderr, flush=True,
            )
    # The durable copy first (RECORD_STORE_URL): a restart on an ephemeral
    # disk brings the live record back, and the seed check below then finds
    # it and copies nothing. A store that cannot be read is not used at all,
    # so a fresh seed can never be mirrored over the durable record.
    record_store = None
    try:
        record_store = store_from_env()
        if record_store is not None and restore_record(data_dir, record_store, MIRRORED_FILES):
            print(f"k-record restored from the record store into {data_dir}", flush=True)
    except Exception as exc:
        record_store = None
        print(f"warning: record store unreadable, running on local files only: "
              f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    if seed_live_record(data_dir):
        print(f"k-record seeded from {SEED_DIR} into {data_dir}", flush=True)

    def no_model(*_args: object) -> str:
        raise RuntimeError("model not configured")

    # ELLE's judgment route (config.elle_route): unset runs rules-only with
    # a warning; a set but bad route stops the boot, naming the setting.
    from .engines.elle_judgment import RULES_ONLY_WARNING, judge_from_env
    try:
        elle_judge = judge_from_env(logger)
    except ConfigError as exc:
        print(f"ELLE route error: {exc}", file=sys.stderr)
        return 2
    if elle_judge is None:
        print(f"warning: {RULES_ONLY_WARNING}", file=sys.stderr, flush=True)
    # ELLE's sectioned reasoning over her open questions runs on the same route.
    from .config import elle_route
    from .engines.elle_questions import make_reasoner
    route = elle_route() if elle_judge is not None else None
    elle_reasoner = make_reasoner(route) if route is not None else None

    # Curator's judge: NIM_API_KEY; NIM_BASE_URL and NIM_MODEL optional.
    from .engines.curator_judge import judge_from_env as curator_judge_from_env
    curator_judge = curator_judge_from_env()
    if curator_judge is None:
        print("warning: Curator has no judge (NIM_API_KEY unset): "
              "inferred subjects stay GREY, unjudged", file=sys.stderr, flush=True)

    # The record is checked first: a tampered record exits 3 before
    # anything else is set up.
    try:
        connector = boot_connector(masks, data_dir, no_model, logger, elle_judge=elle_judge,
                                   elle_reasoner=elle_reasoner, curator_judge=curator_judge,
                                   record_store=record_store, elle_debounce_s=ELLE_DEBOUNCE_S)
    except KatieError as exc:
        print(f"k-record error: {exc}", file=sys.stderr)
        return 3
    connector.reply_fn = model_reply_fn()
    model_map = connector.models()
    print(f"model map: {json.dumps(model_map)}", flush=True)
    # An unconfigured register is a warning, never a boot failure: its
    # turns answer 503 naming the missing setting.
    for name, route in model_map["registers"].items():
        if "error" in route:
            print(f"warning: {name} is not configured: {route['error']}", file=sys.stderr, flush=True)
    host = hosting.bind_host()
    try:
        port = hosting.bind_port()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    server = ThreadingHTTPServer((host, port), make_handler(connector, host))
    print(
        f"connector serving masks={','.join(m.name for m in masks)} "
        f"accounts={','.join(connector.slugs)} (one shared entity) "
        f"recorder={connector.kid_tag} things={len(connector.loop.katie.kidmap())} "
        f"data={data_dir} "
        f"at {hosting.display_url(host, server.server_address[1])}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        # A filing in flight gets a few seconds to land; a stuck judge
        # does not hold the shutdown (the thread is a daemon).
        connector.curator.wait_idle(5.0)
        if connector.elle_worker is not None:
            connector.elle_worker.stop()
        with connector.lock:
            connector.loop.exit_append("connector shutdown")
        if connector.mirror is not None:
            try:  # the last writes, before the disk goes away
                connector.mirror.wait_idle(5.0)
                connector.mirror.sync_now()
            except Exception as exc:
                print(f"warning: record mirror at shutdown: {exc}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
