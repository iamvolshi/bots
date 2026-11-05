# VOLSHi bots — ARCHETRON, Elara, and Caveman, one codebase, one engine layer

The live bots ran on sockets and in-memory hacks: Elara had no
engine loop at all, ARCHETRON's KATIE had `kid=None`, ERIE read
only the last 8 turns, ELLE derived nothing, and a restart wiped
everything. This repo is the port Darren ordered: real engines,
durable memory, runnable on his Windows box the same way
(`python -m bot`, `.env`, `.\update.ps1`).

**Choice recorded:** one bot entrypoint, `CARTRIDGE` env picks the
persona. `cartridges/archetron.json` runs ARCHETRON,
`cartridges/elara.json` runs Elara, `cartridges/caveman.json`
runs Caveman, a CHIMERA 0.6.0 cartridge runs too. Three bots,
one engine layer — not three copies of the code.

## Run it (Windows, Darren's box)

```
D:\Discord\bots
```

1. Clone once: `git clone https://github.com/iamvolshi/bots.git D:\Discord\bots`
2. `cd D:\Discord\bots`
3. Copy `.env.example` to `.env` and fill it in (token + Meta key —
   never paste them anywhere else). Pick the persona:
   `CARTRIDGE=cartridges/archetron.json` or `CARTRIDGE=cartridges/elara.json`
   or `CARTRIDGE=cartridges/caveman.json`
4. `pip install -r requirements.txt` (first time only)
5. `python -m bot`

Check it first without Discord: `python -m bot --dry-run` prints the
boot summary (KID, turns resumed, lessons, tick, chain state).

Update later: stop the bot with Ctrl+C, then `.\update.ps1`
(git pull + pip install + start again). `.env` and `data/` are
never touched by a pull.

## What lives where

```
bot/
  __main__.py      entrypoint: config + cartridge + ARCHE boot
  arche.py         minimal honest ARCHE boot (cartridge in, live loop out)
  bot.py           VolshiBot: Discord client, watchdog, ambient mode
  config.py        env config (.env, CARTRIDGE, DATA_DIR)
  known_persons.py ARCHETRON / Elara / Darren by verified id
  mentions.py      "@Name" -> "<@id>" (incl. the false-log fix)
  model.py         Meta / OpenRouter model client
  persona.py       cartridge loader: flat Discord JSON + CHIMERA 0.6.0
  engines/
    __init__.py    the loop: TEMPE -> KATIE -> ERIE -> ELLE
    tempe.py       TEMPE port, tick persisted across restarts
    katie.py       KATIE port: real KID, hash-chained append-only K-record
    erie.py        ERIE minimal port: retrieval over the durable K-record
    elle.py        ELLE minimal port: derive() actually derives lessons
cartridges/
  archetron.json   ARCHETRON (flat Discord JSON)
  elara.json       Elara (flat Discord JSON, voice copied verbatim)
  caveman.json     Caveman (flat Discord JSON, Mansplainer two-step)
  chimera-example.json  Brunel, CHIMERA 0.6.0 — proves the loader
data/<persona>/    (created at runtime, gitignored — the bot's memory)
  k-record.jsonl   the K-record: turns + session records, hash-chained
  katie-state.json the kernel KID + next k (born once, reloaded after)
  tempe-state.json the TEMPE tick (continues across restarts)
  elle-lessons.jsonl  derived lessons, labelled derived
```

## Caveman — the Mansplainer two-step

Caveman is a full bot, not just a register entry. His cartridge
(`cartridges/caveman.json`, carried over from the paused local
copy in `archetron-discord-bot/cartridges/caveman.json`) sets
`register_render: "MIT_TO_CAVEMAN"` and `register_temperature: 0.35`.

Every Caveman reply is two model calls (`bot/bot.py::_call_model`,
prompts in `bot/register.py`, verbatim from
`trifecta/service/mansplainer.py`):
1. The plain host answer, composed in simple clear English under
   `plain_system_prompt` — never in caveman voice, so the facts
   are stated exactly first.
2. The render through MIT_TO_CAVEMAN at temperature 0.35, which
   changes voice only — its constraint 2 is "Never drop the
   essential truth or consequence of the message."

A `PASS` is never rendered (it would break the ambient gate).
If the render fails, the plain answer is sent instead of silence.
ARCHETRON and Elara have no `register_render`, so they still take
the single call exactly as before. Caveman has no Discord app yet
— no app id exists to put in `bot/known_persons.py`, so the other
bots will not know him by id until Darren creates the app and the
id is added from the live log. Tests: `tests/test_caveman.py`.

## How the loop runs

ARCHE directs: TEMPE stamps the message (day is the only constant,
tick continues across restarts) → ERIE retrieves from the durable
K-record with day/tick/KID provenance, or says cannot-answer →
KATIE registers the turn at birth (KID, hash-chained entry, trust
on the 0.0–1.0 grid) → ELLE derives lessons from the pool
(preference / repetition / correction), appended separately,
labelled derived → the model answers inside that engine context.

Boot reads the record back: prior turns resume as short-term
history, lessons reload, the same KID continues. Shutdown
(Ctrl+C) appends an exit record first, so the next boot knows the
last run ended cleanly.

## REAL vs SOCKET — honest table

| Piece | Status | What that means |
|---|---|---|
| TEMPE | REAL PORT | Python port of the N-10T Rust doctrine (day = only constant, 365/366 containers, remainder day = day 365). Tick now persisted. Not the Rust kernel — no CLI/FFI exists to call it. |
| KATIE | REAL PORT | KID minted at birth (3×u64 BE → 32-char base64url, as in `kid.rs`), SHA-256 hash chain (as in `store.rs`, 0x1f-joined, GENESIS), append-only JSONL, verify on boot, fail closed on no KID / tampered chain. Deviations labelled in `katie.py`: JSONL not Postgres, one global chain per file (Rust: per subject), k_end never closed (supersedes field instead), TEK mapping is the trifecta mirror's. |
| ERIE | MINIMAL PORT | Deterministic keyword retrieval over the durable K-record, provenance day/tick/KID, explicit cannot-answer. Not the full volshi-ai/ERIE engine (planner/binder/docket/trace) — vendoring ~70k LOC for one adapter call was not clean. |
| ELLE | MINIMAL PORT | `derive()` implemented: preference / repetition / correction rules, deduped, lessons appended labelled derived, never rewriting the record. Not the full volshi-ai/ELLE engine (SlowPathCoordinator/gossip/maturity). The CognitiveProvider judgment step is a socket: the provider is the bot's model call, v1 derive() never calls it, no Rule forms from a model judgment. |
| ARCHE boot | MINIMAL | Cartridge consumed once at boot, live state owned after, exit-append + resume. Not the real ARCHEngine (FastAPI, registry Brunel only, 0.4.0 descriptor, no exit-append). This module is the socket the real engine plugs into. |
| Cartridge loader | REAL | Flat Discord JSON + CHIMERA 0.6.0. System-prompt composer builds the voice from identity + character + communication + values + boundaries — the CHIMERA shim only passes communication_style verbatim. Discord-only fields come from `extensions.discord` or honest derived defaults. |
| Known persons | REAL | ARCHETRON 1567893170962833508, Elara 1567844654722846760, Darren 1500742985783050280 — verified ids, in every engine context, so a bot never says "I don't know her yet" about the other bot. |
| Trust | SOCKET | Field present on every entry (authority 0–9, trust = authority/9). v1 records the ungraded midpoint (5, ≈0.56) and the regrade path exists — no scoring model runs in v1. |
| Model | REAL | Meta Muse Spark 1.3 Contributor (default) / OpenRouter Glimmer fallback, as the live bots. |

## Bug fixes carried in (from the live bots)

- **Mention log (a):** `resolve_mentions_with_report()` scanned the
  original text, so digits inside an already-formed `<@id>` were
  logged as "mentions left plain (no id known): @1567893170962833508".
  It now scans the resolved text, skips `<@…>` spans, and skips
  digit-only matches. Test: `test_mentions.py`.
- **Silent death (b):** no heartbeat, no `on_error` /
  `on_disconnect` / `on_resumed` / `on_connect`, no try/except
  around `on_message`. Now: gateway lifecycle handlers that log,
  `on_error` with traceback, `on_message` + `_send` wrapped, and a
  heartbeat log line every 10 minutes. Test: `test_watchdog.py`.

## Tests

```
python -m pytest tests/ -q
```

No token, no network, no Discord connection. Covers: the K-record
round trip (boot → turns → exit-append → restart → resume, KIDs
survive, record append-only, tamper refused), TEMPE day math +
tick persistence, KID minting, mention fix, watchdog handlers,
cartridge loading (flat + CHIMERA), ELLE derivation, ERIE over the
durable pool.

## Sources

- Base skeleton: ARCHETRON bot HEAD 0ed39aa (engine loop +
  cartridge loader); Elara persona verbatim from her bot HEAD
  7b71411 (`bot/persona.py` constants → `cartridges/elara.json`).
- KATIE: `~/workspace/katie-repo` (`kid.rs`, `store.rs`) — ported,
  not vendored (Rust, no FFI/CLI/HTTP).
- ERIE / ELLE: `~/workspace/erie`, `~/workspace/elle-repo` — Python,
  directly importable, but vendoring the full engines was not
  clean for this bot; minimal faithful ports instead, labelled above.
- TEMPE doctrine: `~/workspace/n-10t` (no binary/CLI/FFI).
- CHIMERA 0.6.0 shape: `~/workspace/chimera-verify`
  (`app/models/cartridge.py`, `app/integrations/archengine.py`).
- The two live bot repos are untouched by this work.
