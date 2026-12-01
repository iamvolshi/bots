# OCME-016-hack: ELLE works the record on her own schedule

Repo `iamvolshi/bots`, branch `feat/elle-background`, cut from main `ea0a1f7`. Not merged.

## What changed
- `bot/elle_worker.py` (new, ~150 lines). One thread watches the K-record size. The record moves past ELLE's marker and stays still for the debounce (5 s, `ELLE_DEBOUNCE_S`): one pass runs. The pass is `derive()` over the unprocessed turns, then `work_questions()`. Results go to the record and the lessons log as on a turn.
- Marker: `processed_entries` in `elle-state.json`, next to the lessons log. A restart reads it and does not re-scan. No file (fresh boot): the marker is the current record size, so the seed is never scanned. A chat turn moves the marker past its own entries.
- Model calls: only for new candidates (derive judges new ones only) and a non-empty open pile (reason() returns at once on an empty one). No candidates, no open questions: no call. A record that did not move: no pass.
- Chat: background work never posts. The next turn's `elle_work` merges what passes opened/closed/changed since the last turn. Same four keys. `/lessons` and `/questions` read current state, no new endpoint.
- `boot_connector(..., elle_debounce_s=)` starts the worker; `main()` passes 5.0. Tests and the Discord path start none.
- Untouched: record format, seed KIDs 1-29, 0-9 scale, model routing, derive rules, question folder shape, Discord bot. No model id in code. No keep-alive.

## Seed-gate choice: mirror-only
`elle-lessons.jsonl` and `elle-state.json` are in `MIRROR_ONLY_FILES`. The mirror carries them and `restore_record` brings them back (`MIRRORED_FILES`). `SEED_FILES` and `seed_live_record` are unchanged: a seed with no lessons log still seeds, and a missing log at boot is an empty pile. Pinned by `test_a_fresh_boot_seeds_from_the_seed_dir_with_no_lessons_log`.

## Tests (`tests/test_elle_background.py`, 7)
1. Turn written straight to the record, no /chat: lesson on the next pass (and the real thread does it by itself).
2. No record change: 0 passes, judge and reasoner never called. A turn with no candidate: a pass, still no call.
3. Burst of 3 turns inside the window: one pass.
4. Restart on a wiped disk: log, marker, held pile and open question restored; judge not asked again.
5. Next chat turn's `elle_work.opened` carries the background question, once.
6. Fresh seed with no lessons log boots with an empty pile.
Mutation check: dropping the log from the mirror list fails 4; dropping the merge fails 5. 1-3 need the worker, so they fail without it.
Full suite: 422 passed, 2 skipped (main: 415 + 2). ELLE, Curator, dog tests pass.

## Local proof
`_proof/elle-background/local-run.txt`. Two turns written to the record, no chat. After 0.7 s `/lessons` shows "Darren loves prog rock", `/questions` shows the correction question, 1 pass. The next turn's `elle_work.opened` lists that question.

## Unproven
Live Render run (waits for Darren's deploy), Postgres mirror of the two new files (memory double only), a real NIM judge/reasoner pass.

## Limits
The pass holds the connector lock, so a chat turn can wait on a judge call (up to about 20 s). A candidate whose judge call failed is not retried in the background; the next chat turn re-derives it. Any record growth (a Curator filing) triggers a pass, which calls the reasoner when questions are open.
