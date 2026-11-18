# Review: hosting the connector

Reviewer: Code Review Sage (independent subagent, read-only, no memory or
lessons). Brief: `docs/connector-hosting-review-brief.md`. Branch
`feat/host-connector`, base `2b960dd`.

## Round 1: PASS WITH FIXES

Confirmed: items 1-6 and 8-10 of the order. `CONNECTOR_HOST` defaults to
`127.0.0.1`; `PORT` wins over `CONNECTOR_PORT`, then 8787; the loopback Host
rule and the Origin rule are unchanged; the log prints the real bind;
`/health` returns only `{ok, persona}`; `.env.example` has placeholders
only; no new dependencies; `render.yaml` has no key values and no `BOOK_*`
keys. Accepting any Host on a public bind was judged safe with the Origin
rule, and it meets "answers at its own public hostname".

| # | Sev | Finding | Outcome |
|---|---|---|---|
| 1 | MED | `.python-version` `3.14` is partial; pin a full X.Y.Z, add `PYTHON_VERSION` | Disputed with Render's Python page: the file may omit the patch; only the env var needs X.Y.Z. Kept `3.14`, one source; the notes say why. Withdrawn by the Sage in round 2. |
| 2 | LOW | No-Origin clients can spend model credits | Stated in the notes as by-design (public app, no auth, no-Origin served); rate limit or token is a later option |
| 3 | LOW | `/health` outside the lock | Safe (reads only the booted slug); no change |
| 4 | LOW | `/health` is GET only | Noted; there is no `do_HEAD`, so a HEAD gets 501 |
| 5 | LOW | No `region` in `render.yaml` | Darren's call; no change |
| 6 | LOW | Notes said 70 lines for `hosting.py` | Corrected to 66 |

## Round 2: PASS

The item-1 rebuttal holds (the Sage fetched Render's page). Two LOWs: a
stray blank line in the notes (removed) and `do_HEAD` absence confirmed
only in the diff (confirmed across `bot/connector.py`: `do_GET`, `do_POST`,
`do_OPTIONS` only).

## Evidence

- `python -m pytest -q`: 187 pass (172 at base + 15 in
  `tests/test_hosting.py`).
- `render.yaml` parsed (PyYAML); secrets `sync: false` with no value; no
  `BOOK_*`.
- Key sweep of the diff (`sk-...`, `LLM|...|`, 32+ character tokens,
  `AKIA...`, `Bearer <token>`, `_KEY=<value>`): only long test-function names
  and the test string `secret-key-value`. No key.
- Real run on `0.0.0.0` with a stubbed model: results tabled in
  `docs/connector-hosting.md`.
