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
    GET  /entries               the whole record, record order
    GET  /belief-pool?at=<ms>   entries live at that moment
    GET  /chain?kid=&subject=   one subject's entries, record order
    GET  /kidmap                KID handle -> KID tag
    GET  /models                the live register -> provider/model map
    GET  /health                ok + the booted persona slug (hosting)

Boots like the bot: CARTRIDGE picks the ONE persona, DATA_DIR is the
base, the record is data/<slug>/. A tampered record refuses to boot
(exit 3), as `python -m bot` does. Reads go through the loop's own
parsing (KatieKernel._load_chain, KatieRecord.from_line); this file
never reads the K-record itself. /chat runs EngineLoop.run ->
model.generate_reply with the cartridge system_prompt ->
EngineLoop.record_reply. HTTP only: no Discord, no ambient, no tags.

Limits, said plainly:
- One booted persona. /chat with another persona name is refused
  (HTTP 409) with the booted one named.
- Register (Frankenstein's book / movie) picks the MODEL from config
  (config.register_route: Movie -> MOVIE_PROVIDER/MOVIE_MODEL, default
  meta Spark, independent of MODEL_PROVIDER; Book -> BOOK_PROVIDER, mercury or subq,
  no default) and the voice from the cartridge's register_prompts when
  it has them. Every /chat reply says which provider + model served
  it in served_by. A Book turn with no Book config is refused (503)
  before anything is recorded; it never falls back to Movie.
- POST /update is not served. The app's live adapter keeps its
  typed error for it.
- No reply links: the loop marks no spans in its replies.
- KID: the seam wants a number, the loop has one 32-char tag per
  kernel. The connector names the booted kernel 1 and serves the
  real tag as its label in /kidmap. One kernel, one handle.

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

import asyncio
import json
import logging
import os
import re
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, unquote, urlsplit

from .arche import boot_arche
from .config import ConfigError, Route, load_dotenv, register_route, route_for, REGISTERS
from .engines import EngineLoop
from .engines.erie import ErieResult
from .engines.katie import KatieError, KatieRecord
from .persona import Persona, load_cartridge
from . import hosting

# The seam's number for the one booted kernel (see the KID note above).
CONNECTOR_KID = 1
# The loop keys turns by channel; HTTP turns go in this one.
CONNECTOR_CHANNEL_ID = 1
# Who the loop records as the speaker of an HTTP turn.
CONNECTOR_SPEAKER = "Audit UI"
_LOOPBACK_ORIGIN = re.compile(r"http://(127\.0\.0\.1|localhost)(:\d{1,5})?")
# Largest request body read; a /chat or /ask body is a few hundred bytes.
MAX_BODY_BYTES = 1_000_000

# reply_fn(route, user_text, history, system_prompt, engine_context) -> reply
ReplyFn = Callable[[Route, str, list, str, str], str]
# resolve(register or None) -> Route; raises ConfigError
Resolver = Callable[[str | None], Route]


def default_resolve(register: str | None) -> Route:
    """No register: the loop's own route (MODEL_PROVIDER / MODEL_NAME).
    A register: its configured route (config.register_route)."""
    if register is None:
        return route_for(
            os.environ.get("MODEL_PROVIDER", "meta"),
            os.environ.get("MODEL_NAME", "").strip(),
        )
    return register_route(register)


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


def map_entry(record: KatieRecord) -> dict:
    """One loop KatieRecord as one seam Entry (mapping table, notes.md)."""
    return {
        "id": record.event_id,
        "kid": CONNECTOR_KID,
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
    """The eight calls, over one booted loop. Not thread-safe by
    itself: the HTTP server holds `lock` around every call."""

    persona: Persona
    loop: EngineLoop
    reply_fn: ReplyFn
    resolve: Resolver = default_resolve
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def kid_tag(self) -> str:
        assert self.loop.katie.kid is not None
        return self.loop.katie.kid.tag

    # -- record reads ------------------------------------------------

    def entries(self) -> list[dict]:
        return [map_entry(r) for r in self.loop.katie.entries()]

    def belief_pool(self, at_ms: int) -> list[dict]:
        return [
            map_entry(r) for r in self.loop.katie.entries()
            if is_live_at(r, at_ms)
        ]

    def chain(self, kid: int, subject: str) -> list[dict]:
        self._known_kid(kid)
        return [
            map_entry(r) for r in self.loop.katie.entries()
            if r.subject == subject
        ]

    def kidmap(self) -> dict:
        return {str(CONNECTOR_KID): self.kid_tag}

    def record(self, account_id: str) -> dict:
        if account_id != self.persona.slug:
            raise ConnectorError(
                404,
                f"no record for account {account_id!r}: this connector "
                f"serves the record of {self.persona.slug!r}",
                booted_account=self.persona.slug,
            )
        fields: dict[str, list[dict]] = {}
        for r in self.loop.katie.entries():
            fields.setdefault(r.subject, []).append(map_entry(r))
        return {"account_id": account_id, "fields": fields}

    def _known_kid(self, kid: int) -> None:
        if kid != CONNECTOR_KID:
            raise ConnectorError(
                404,
                f"no KID {kid}: this connector serves one kernel, KID "
                f"{CONNECTOR_KID} ({self.kid_tag})",
                served_kid=CONNECTOR_KID,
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

    def _lesson(self, text: str) -> dict | None:
        return next((l for l in self.lessons() if l["detail"] == text), None)

    # -- ask + chat --------------------------------------------------

    def ask(self, body: dict) -> dict:
        question = body.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ConnectorError(400, "POST /ask needs a non-empty string 'question'")
        erie = self.loop.erie.retrieve(pool=self.loop._pool(), query=question)
        return ask_result(question, erie)

    def chat(self, body: dict) -> dict:
        message = body.get("message")
        if not isinstance(message, str) or not message.strip():
            raise ConnectorError(400, "POST /chat needs a non-empty string 'message'")
        persona = body.get("persona")
        if persona is not None and persona != self.persona.name:
            raise ConnectorError(
                409,
                f"persona {persona!r} is not booted: this connector serves "
                f"{self.persona.name!r}",
                booted_persona=self.persona.name,
            )
        register = body.get("register")
        if register is not None and register not in REGISTERS:
            raise ConnectorError(
                400, f"register must be one of {', '.join(REGISTERS)}, got {register!r}"
            )
        # Resolve the route BEFORE the loop runs: an unconfigured
        # register records nothing and never falls back to another.
        try:
            route = self.resolve(register)
        except ConfigError as exc:
            what = f"{register.capitalize()} is not configured" if register else "the model is not configured"
            raise ConnectorError(
                503, f"{what}: {exc}", register=register, missing_config=str(exc),
            ) from None
        voice = self.persona.voice_for(register)
        history = self.loop.resume_turns(CONNECTOR_CHANNEL_ID)
        ctx = self.loop.run(
            user_text=message,
            channel_id=CONNECTOR_CHANNEL_ID,
            trigger="connector",
            author_name=CONNECTOR_SPEAKER,
            self_name=self.persona.name,
            self_description=self.persona.description,
        )
        try:
            reply = self.reply_fn(route, message, history, voice, ctx.to_text())
        except Exception as exc:  # the model call failed
            # The user turn is already recorded, as in the bot on a
            # ModelError. The detail goes to the log, not the reply:
            # provider error text can carry request details.
            logging.getLogger("connector").warning("model call failed: %s", exc)
            raise ConnectorError(
                502, "model call failed (see the connector log); "
                "the message was recorded, no reply was"
            ) from exc
        reply = reply[: self.persona.max_reply_chars]
        lessons_in_prompt = list(ctx.lessons)
        new_lessons = self.loop.record_reply(
            channel_id=CONNECTOR_CHANNEL_ID, reply=reply, ctx=ctx,
            author_name=self.persona.name,
        )
        reply_record = self.loop.katie.entries()[-1]
        all_lessons = self.lessons()
        injected = [l for l in all_lessons if l["detail"] in lessons_in_prompt]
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
                "katie": [
                    {
                        "kid": CONNECTOR_KID,
                        "subject": r.subject,
                        "entry_id": r.event_id,
                        "seated": True,
                    }
                    for r in (ctx.record, reply_record)
                ],
            },
        }

    def models(self) -> dict:
        """The live register -> provider/model map, from config."""
        def one(register: str | None) -> dict:
            try:
                return self.resolve(register).public()
            except ConfigError as exc:
                return {"error": str(exc)}

        voices = [name for name, _ in self.persona.register_prompts]
        return {
            "persona": self.persona.name,
            "default": one(None),
            "registers": {r: one(r) for r in REGISTERS},
            "register_voices": voices,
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
            return {"ok": True, "persona": self.persona.slug}
        query = parse_qs(parts.query)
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
                if path.startswith("/record/"):
                    return self.record(unquote(path[len("/record/"):]))
            if method == "POST":
                if path == "/chat":
                    return self.chat(body or {})
                if path == "/ask":
                    return self.ask(body or {})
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

        def _send(self, status: int, payload: object) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._cors()
            self.end_headers()
            self.wfile.write(data)

        def _run(self, method: str) -> None:
            if not hosting.host_allowed(self.headers.get("Host"), bound_to):
                self._send(403, {"error": "host not allowed: call the connector at 127.0.0.1 or localhost"})
                return
            if not origin_allowed(self.headers.get("Origin")):
                self._send(403, {"error": "origin not allowed: the connector serves loopback pages "
                                 "and CONNECTOR_ALLOW_ORIGINS only"})
                return
            body = None
            if method == "POST":
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if length < 0:
                    self._send(400, {"error": "bad Content-Length"})
                    return
                if length > MAX_BODY_BYTES:
                    self._send(413, {"error": f"request body over {MAX_BODY_BYTES} bytes"})
                    return
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except ValueError:
                    self._send(400, {"error": "request body is not JSON"})
                    return
                if not isinstance(body, dict):
                    self._send(400, {"error": "request body must be a JSON object"})
                    return
            try:
                self._send(200, connector.handle(method, self.path, body))
            except ConnectorError as exc:
                self._send(exc.status, exc.body)
            except Exception:  # a bug: still answer in words
                logging.getLogger("connector").exception("connector failed")
                self._send(500, {"error": "connector failed (see the connector log)"})

        def do_GET(self) -> None:  # noqa: N802
            self._run("GET")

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
    """The real model call: model.generate_reply on the turn's route."""
    from .model import generate_reply

    def reply(route: Route, user_text: str, history: list, system_prompt: str, engine_context: str) -> str:
        return asyncio.run(
            generate_reply(
                provider=route.provider, model=route.model,
                api_key=route.api_key, meta_url=route.url,
                user_text=user_text, history=history,
                system_prompt=system_prompt, engine_context=engine_context,
            )
        )

    return reply


def boot_connector(
    persona: Persona, data_dir: Path, reply_fn: ReplyFn,
    logger: logging.Logger | None = None,
    resolve: Resolver = default_resolve,
) -> Connector:
    """Boot the loop as the bot does. Raises KatieError on a
    tampered record: fail closed, never serve it."""
    boot = boot_arche(persona, data_dir, logger or logging.getLogger("connector"))
    return Connector(persona=persona, loop=boot.loop, reply_fn=reply_fn, resolve=resolve)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logger = logging.getLogger("connector")
    base = Path(__file__).resolve().parent.parent
    load_dotenv(base / ".env")
    cartridge = Path(os.environ.get("CARTRIDGE", "cartridges/archetron.json"))
    if not cartridge.is_absolute():
        cartridge = base / cartridge
    try:
        persona = load_cartridge(cartridge)
    except (OSError, ValueError) as exc:
        print(f"cartridge error: {exc}", file=sys.stderr)
        return 2
    data_dir = Path(os.environ.get("DATA_DIR", "data")) / persona.slug

    def no_model(*_args: object) -> str:
        raise RuntimeError("model not configured")

    # The record is checked first: a tampered record exits 3 before
    # anything else is set up.
    try:
        connector = boot_connector(persona, data_dir, no_model, logger)
    except KatieError as exc:
        print(f"k-record error: {exc}", file=sys.stderr)
        return 3
    connector.reply_fn = model_reply_fn()
    if not persona.register_prompts:
        # A persona without registers serves every turn on the loop's
        # own route: it must be configured. Register routes are
        # checked per turn and reported by GET /models.
        try:
            default_resolve(None)
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    model_map = connector.models()
    print(f"model map: {json.dumps(model_map)}", flush=True)
    if persona.register_prompts:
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
        f"connector serving persona={persona.name} account={persona.slug} "
        f"kid={CONNECTOR_KID}:{connector.kid_tag} data={data_dir} "
        f"at {hosting.display_url(host, server.server_address[1])}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        with connector.lock:
            connector.loop.exit_append("connector shutdown")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
