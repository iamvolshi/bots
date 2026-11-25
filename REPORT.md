# REPORT: OCME-003-hack, the Curator's folders survive a restart

Branch `feat/curator-folders-persist`, off bots main `2bc03a7`. Not merged.

## Why they vanish

`hackenstein-connector` is on Render's free plan, which has no disk. The
record is files in `data_dir`:

1. A restart wipes `data_dir`.
2. The next boot finds no `k-record.jsonl` and copies the seed in.
3. Every Curator folder is gone.

Read live on 2026-11-25: 29 entries, 0 folders.

## The store picked: an external Postgres, not a Render disk

- **Why not a Render disk:** it needs a paid plan, so it costs money, and that is Darren's call. A free Postgres (Supabase or Neon) costs nothing.
- **How it works:** `bot/record_store.py` keeps a byte-exact copy of the four record files (`k-record.jsonl`, `katie-state.json`, `tempe-state.json`, the kidmap) in one table, `hackenstein_record_chunks`.
- **What stays the same:** the record format, the seed rule, KIDs 1-29 and the filing rule.

| When | What happens |
|---|---|
| Boot, before the seed check | No live record, and the store has one: the files are written back, then the seed check finds a live record and copies nothing |
| After a `/chat` turn, a filing, the boot and shutdown | `RecordMirror` (its own thread) reads the files under the lock and uploads outside it, in one transaction. Append-only files send only their new tail |
| The stored record is not the head of the live one | The sync stops with `RecordMismatch`. A fresh seed or another machine's record never overwrites the durable copy |
| The store is unreadable at boot | Not used at all for that process, with a warning. Local files only, as before |
| A mirror write fails | Logged. The reply and the filing stand, and the next sync retries |
| `RECORD_STORE_URL` unset | Nothing changes |

Also: `/entries` now sends `case_file` (the event ids a folder's case file
points at) on Curator folder entries only, so the app can count and open
them. The folder content is not served. `render.yaml` gains a
`RECORD_STORE_URL` row (`sync: false`), and `requirements.txt` gains
`psycopg[binary]`.

## Tests

403 passed (391 before). New: `tests/test_record_store.py`, 12 tests.
- Two of them run on real Postgres when `RECORD_STORE_TEST_URL` is set. Run 2026-11-25 on a local Postgres 16 in Docker: they pass.
- **The restart test:** file the dog folder, delete the data dir, then boot on a fresh dir through the store. Every entry is back byte for byte, the dog folder and its `case_file` are there, the chain verifies, KIDs 1-29 are untouched, and the seed did not copy.

## The Render restart proof: not done

The order asks for a real Render restart. This machine has no Render access,
and the service deploys from main. To run it:

1. Make a free Postgres and copy its URL.
2. Set `RECORD_STORE_URL` on `hackenstein-connector` (Render > Environment).
3. Deploy this branch.
4. Ask the dog question once, then wait a minute.
5. Restart the service (Render > Manual Deploy > Restart service).
6. Run `GET /entries`. `curator-folder-dog` and its `case_file` must still be there.

## Unproven

- **The Render restart** (above).
- **A turn in flight** when the restart hits. The mirror runs after the turn; a restart in that second loses that one turn. On a normal shutdown, the last writes are synced.
