# Hosting the connector (Render)

Darren's order: "this needs to be like an app some rando can use on
internet." The connector runs on Render in the HACKENSTEIN project and
answers the deployed site at https://hackenstein.netlify.app, with no
dependence on his computer.

Base: `main` at `2b960dd`. Branch: `feat/host-connector`. The Kiroween repo
is untouched. No Render resource was created by the builder.

## What changed

| File | Change |
|---|---|
| `bot/hosting.py` (new, 66 lines) | the hosting seam: `bind_host()`, `bind_port()`, `host_allowed(host, bound_to)`, `display_url()` |
| `bot/connector.py` | uses the seam; `GET /health`; the startup log prints the real bind address; docstring says loopback by default, public by opt-in |
| `render.yaml` (new) | the Render Blueprint for the web service |
| `.python-version` (new) | `3.14`, read by Render |
| `.env.example` | the connector, hosting and model-switch variables, placeholders only |
| `tests/test_hosting.py` (new) | 15 tests |
| `tests/test_connector.py` | the loopback-only test now checks the loopback default |

`bot/connector.py` is 642 lines (it was 633 at base, not 593 as the order
says). The hosting logic went into its own small module so the connector
gained only the wiring and `/health`; no second concept was added to it.

## Environment

| Variable | Meaning | Default |
|---|---|---|
| `CONNECTOR_HOST` | bind address | `127.0.0.1` |
| `PORT` | port; wins when set (Render sets it) | unset |
| `CONNECTOR_PORT` | port when `PORT` is unset | `8787` |
| `CONNECTOR_ALLOW_ORIGINS` | browser origins allowed besides loopback pages, comma-separated | none |

A `PORT` or `CONNECTOR_PORT` that is not 0-65535 stops the connector with
exit 2 and a message naming the variable.

## Host rule

| Bound to | Host header served |
|---|---|
| loopback (`127.0.0.1`, `localhost`, `::1`) | loopback Hosts only, as before (403 otherwise) |
| anything else (`0.0.0.0` on Render) | any Host |

Why any Host on a public bind: the Host check exists to stop a DNS-rebound
web page from reaching a service on this computer. A public service is
reachable at its public name by design, and Render's health checker may
address the instance by an internal name (Render's health-check docs
describe probes to the service's port but do not name the Host it sends),
so a fixed Host list could fail the health check and keep the deploy from
going live. The browser defence stays the Origin rule, unchanged: a request
with an Origin is served only for loopback pages or
`CONNECTOR_ALLOW_ORIGINS`; any other Origin gets 403 on every method,
including a POST with no preflight. A request with no Origin (curl,
scripts) is served.

Known exposure, by the order's design: anyone with the public URL can call
`POST /chat` and `POST /ask` from a script (no Origin) and spend model
credits. The order asks for a public app with no auth and no-Origin requests
served, so this is not closed here. A rate limit or a token is a later
option, Darren's call.

## `/health`

Matched for `GET` only (Render's health check uses GET; there is no
`do_HEAD`, so a HEAD gets the server's 501, not a hang).

`GET /health` -> `200 {"ok": true, "personas": ["frankenstein", "elara", "archetron"]}` (since the shared-entity round; it named one booted slug before). No secrets,
no model names, no record data. It answers outside the call lock, so a
health check is not held up by a running model call.

## `render.yaml`

| Key | Value |
|---|---|
| type / runtime / plan | `web` / `python` / `free` |
| buildCommand | `pip install -r requirements.txt` |
| startCommand | `python -m bot.connector` |
| healthCheckPath | `/health` |
| `CARTRIDGE` | removed in the shared-entity round: the connector loads all three masks |
| `CONNECTOR_HOST` | `0.0.0.0` |
| `CONNECTOR_ALLOW_ORIGINS` | `https://hackenstein.netlify.app,https://iamvolshi.github.io,https://hackenstein-demo.netlify.app` |
| `META_MODEL_API_KEY`, `INCEPTION_API_KEY`, `SUBQ_API_KEY` | `sync: false`, no value |
| `OPENROUTER_API_KEY`, `NVIDIA_API_KEY` | `sync: false`, no value |
| `RECORD_STORE_URL` | `sync: false`, no value |
| `ELLE_PROVIDER` | `subq` |
| `ELLE_MODEL` | `subq-savant-1.4` |

Not in the file: `BOOK_PROVIDER` / `BOOK_MODEL` (Book has no default; Darren
sets them when he picks) and `SUBQ_MODEL` (the id comes from the SubQ
console). With no Book config the service boots, warns once in the log,
reports Book's config error in `/models`, and answers a Book turn with 503.

Python: `.python-version` = `3.14`. Render's Python page says this file
may omit the patch version (Render then uses the latest 3.14.x); only the
`PYTHON_VERSION` env var needs a full `X.Y.Z`, so the pin is kept in one
place, the file. `requirements.txt` says 3.11+. Render's current default
line is 3.14.10 (per render.com/docs/python-version, checked during
verification). The suite was reproduced on Python 3.12.3 during
verification; a 3.14 suite run is unverified. The connector itself never
imports discord, so the Render service is unaffected either way.
No new dependencies.

Record: the instance's own data dir (`data/entity/` since the shared-entity round; older per-persona dirs are not loaded, and the connector warns at boot when it finds one), which resets
when the free instance restarts. Known free-tier trade.

## Verification

- `python -m pytest -q`: 187 pass (172 at base + 15). The two ambient tests'
  `data/ambient-claims/111-*.claim` files were deleted before and after the
  run (pre-existing flake).
- `render.yaml` parsed with PyYAML: every key above present; the three
  secrets are `sync: false` with no `value`; no `BOOK_*` key.
- Real run, scratch data dir, model stubbed (a local stub speaking the
  chat-completions shape, reached through the real model client via
  `META_MODEL_API_URL`; the key was the string `stub-not-a-key`): booted as
  Frankenstein with `CONNECTOR_HOST=0.0.0.0 PORT=18787`. The log said
  `at http://0.0.0.0:18787`; the socket listened on `0.0.0.0:18787`. Calls
  sent to 127.0.0.1 with `Host: hackenstein-connector.onrender.com`:

| Case | Response |
|---|---|
| `GET /health` | `200 {"ok": true, "persona": "frankenstein"}` |
| `OPTIONS /chat`, Origin `https://hackenstein.netlify.app` | `204`, `Access-Control-Allow-Origin: https://hackenstein.netlify.app` |
| `POST /chat` Movie, same Origin | `200`, `served_by {"provider": "meta", "model": "muse-spark-1.3-contributor"}`, reply "Stub model: me here.", ACAO echoed |
| `POST /chat`, Origin `https://evil.example` | `403 {"error": "origin not allowed: ..."}`, no ACAO |
| `GET /models`, no Origin | `200`, Movie route, Book `{"error": "BOOK_PROVIDER not set ..."}` |
| `POST /chat` Book, no Book config | `503 {"error": "Book is not configured: BOOK_PROVIDER not set ..."}` |

## After this round (Darren's)

Create the service from `render.yaml` in the HACKENSTEIN project, set the
three keys and the Book choice in the dashboard, then put the service URL in
Netlify's build settings as `VITE_CONNECTOR_URL` and check the site end to
end.
