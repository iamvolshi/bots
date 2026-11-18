# Review brief: hosting the connector on Render

READ-ONLY. Do not edit, commit, push, start servers or call any API.
First line: `VERDICT: PASS`, `VERDICT: PASS WITH FIXES` or `VERDICT: FAIL`,
then numbered findings (HIGH / MED / LOW, file:line, fix).

Repo `D:\Discord\bots`, branch `feat/host-connector`. Diff:
`git diff 2b960dd..HEAD`. Notes: `docs/connector-hosting.md`.

## The order (must be true)

1. `CONNECTOR_HOST` bind, default `127.0.0.1`; local runs with nothing set
   behave exactly as before.
2. Port: `PORT` wins, else `CONNECTOR_PORT`, else 8787.
3. Host rule follows the bind: loopback bind = loopback Hosts only (as
   before); `0.0.0.0` = answers at its public hostname. Origin rule
   unchanged: browser pages only from loopback or `CONNECTOR_ALLOW_ORIGINS`;
   no-Origin requests served.
4. `GET /health` 200, small JSON: ok + booted persona slug. No secrets, no
   model names, no record data.
5. Startup log prints the real bind address.
6. Docstring: loopback by default, public opt-in via env.
7. `render.yaml`: python, build `pip install -r requirements.txt`, start
   `python -m bot.connector`, plan free, health `/health`; env `CARTRIDGE`
   frankenstein, `CONNECTOR_HOST` 0.0.0.0, `CONNECTOR_ALLOW_ORIGINS`
   `https://hackenstein.netlify.app`; `META_MODEL_API_KEY`,
   `INCEPTION_API_KEY`, `SUBQ_API_KEY` as `sync: false` with no value;
   no `BOOK_PROVIDER` / `BOOK_MODEL`. No key value anywhere.
8. `.env.example` documents `CONNECTOR_HOST`, `CONNECTOR_PORT`,
   `CONNECTOR_ALLOW_ORIGINS`, `MOVIE_PROVIDER`, `MOVIE_MODEL`,
   `BOOK_PROVIDER`, `BOOK_MODEL`, `SUBQ_API_KEY`, `SUBQ_MODEL`,
   `INCEPTION_API_KEY`, `MERCURY_MODEL`, placeholders only.
9. Python version pinned the way Render reads it, matching 3.11+. No new
   dependencies.
10. KEEP: the seam contract (8 calls, `ChatTurn`, `served_by`, `/models`,
    503/409, 1 MB cap), one booted persona, `.env` never committed, no
    second concept in `connector.py`, no new file over ~500 lines.

## Look hardest at

- The decision that a public bind accepts ANY Host (see the notes for the
  reasoning). Is that safe given the Origin rule, and does it meet "answers
  at its own public hostname"?
- `/health` answering outside the lock: any race or data leak?
- Anything in `render.yaml` Render would reject or misread
  (`runtime: python`, `plan: free`, `sync: false` keys).
- Whether `.python-version` = `3.14` is the right pin against
  `requirements.txt` ("Python 3.11+") and discord.py.
- Tests: bind/port resolution, Host rule in both modes, `/health` with no
  secrets, allowed Origin served and other origin refused at a public Host,
  no-Origin served.

## Evidence claimed

- `python -m pytest -q`: 187 pass (172 at base). Pre-existing flake: delete
  `data/ambient-claims/111-*.claim` before and after a run.
- Real run results are tabled in the notes.
