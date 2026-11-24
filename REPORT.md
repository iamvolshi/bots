# REPORT: OCME-003 + 003a + 003b, Curator subject-finding on the case crawler method

Branch `feat/curator-case-crawler`, off bots main `c0c9936` (main `388aef8`
merged in). Not pushed to main; Render deploys after Darren merges.

## What changed

| File | Change |
|---|---|
| `bot/engines/curator_cases.py` (new) | The case crawler method: user turns only, newest first, 100-turn budget; EXPLICIT (named by the user) or GREY (inferred from the flow); shade counted; case file on the skill's template, dated pointers. A failed judge tier keeps the previous tier's standing |
| `bot/engines/curator_judge.py` (new) | The judge: Nemotron 3 Ultra over chat completions, three tiers, strict JSON |
| `bot/engines/curator.py` | `subjects()` is now the case crawler; folders refile when a case file changes |
| `bot/connector.py` | `/chat` asks the Curator to file and returns; holds the judge (`NIM_API_KEY`); `/curator/file` reports status and shade; the lock is an RLock |
| `bot/curator_worker.py` (new) | The Curator's own thread: files after each turn, off the reply path (OCME-003b) |
| `skills/transcript-case-crawler/SKILL.md` (new) | The spec, next to the work |
| tests | `tests/test_curator.py` (27 tests); four old tests that pinned 29 corpus folders now pin zero |

Scope guard: the Curator reads only `subject == "turn"`, `role == "user"`.
A source, a folder, an ELLE question or bookkeeping is never read, so the
corpus can never file a folder.

## The judge (OCME-003a)

- Model: `nvidia/nemotron-3-ultra-550b-a55b`, read in NVIDIA's live model list on 2026-11-23.
- Endpoint: `POST <NIM_BASE_URL>/chat/completions`. `NIM_BASE_URL` defaults to `https://integrate.api.nvidia.com/v1`. The key is in `NIM_API_KEY`, env only. Temperature 0.
- The CLM, Jev and Jebadiah wiring is gone. One judge, one transport.
- The tiers, each narrowing the one before:
  1. choice + score: `{"probabilities": {...every candidate, "none"}, "lasting": 0-2}`. A candidate stands at 10% or more, at most 4.
  2. choice: `{"probabilities": {...standing, "none"}}`. This keeps the best one, plus the runner-up when it has at least half the best's share.
  3. noul: `{"yes": {...survivors}}`. A survivor is kept when yes is 50% or more.
- Strict parsing: a `<think>` block and one json code fence are stripped. Anything else that is not the exact object, with every key present and every value in range, is a failed tier.
- Failed tier: the previous tier's standing stays, marked "not judged". A failed tier 1 keeps every inferred case, GREY.
- No key: the judge is off, and inferred cases stay GREY, "not judged".

## The reply never waits (OCME-003b)

Darren, Nov 23: nothing waits for the Curator. Mechanism: one background
thread (`CuratorWorker`). `/chat` calls `request()` and returns. The thread
files in three phases:

| Phase | Lock | Speed |
|---|---|---|
| snapshot the user's turns | connector lock | fast |
| find cases + judge (Nemotron, his own key and connection) | none | slow, up to minutes |
| write the folders | connector lock | fast |

- Turns that land mid-filing fold into the next run (each run reads every turn).
- `POST /curator/file` runs the same three phases outside the HTTP lock, so it never holds chat.
- A filing failure is logged (`last_error`); the turn stands. A failed judge tier still leaves cases "not judged".
- The lock became re-entrant and `chat()` takes it itself, so even a direct call never writes beside the Curator's thread.
- Shutdown gives a filing in flight 5 s; the thread is a daemon.

Proof (tests, stub judge that sleeps 3 s): the `/chat` reply that triggers
judging returns in under 1 s with the same reply, while the judge is still
running; a second `/chat` during the judgment also returns in under 1 s; the
`greenhouse` folder lands after; the chain verifies. A broken filing and a
broken judge: every turn stands, the reply is unchanged, the next filing works.

## Tests

389 passed (floor 386), three runs in a row. `python -m compileall bot` is clean.

- Tiers, proven against a stub transport:
  - three tiers narrowing;
  - top two kept, then one said no;
  - a fenced reply parses;
  - prose fails its tier;
  - five out-of-shape replies fail tier 1;
  - a failed tier 3 keeps tier 2's standing;
  - transport down;
  - a named subject never calls the judge;
  - env wiring, with the retired CLM and Jev vars ignored.
- The dog still files `curator-folder-dog`: EXPLICIT, shade 1, "curious, asked about Frankenstein's dog". "I like dogs" refiles it at shade 2. The corpus saying "dog" files nothing.

## Unproven

- **Live judging.** No `NIM_API_KEY` is on this machine. A keyless call to the endpoint answered HTTP 401. No live round trip is recorded.
- **Live record at 29 after the redeploy.** This needs the merge and Render.
- **The live dog turn.** It is a test turn, and the only one allowed.
- **Live timing.** The no-wait proof is against a stub judge; the live judge is unproven until `NIM_API_KEY` is set.
- **Folder lag.** A folder appears seconds to minutes after its turn, not with it. `/curator/ask` right after a turn may not see it yet.

## Flags (Darren's call)

1. **Shade:** the opening instance is 1, and each independent support adds 1. So 8 supports make 9 (black). A GREY case at 8-9 is "fact".
2. **Inferred candidates** are words the user repeats across two or more distinct turns. The judge decides which of them are cases.
3. **Named subjects** need the user's cue words ("about X", "I like X"). "Did he have a dog?" is only inferred.
4. **Latency:** fixed in OCME-003b. The judge's up to 3 calls (60 s each) now run on the Curator's thread, never before a reply.
5. **Free tier:** 40 requests a minute and 10,000 a day. At 3 calls a turn, that is about 13 turns a minute.
6. **Cut-offs:** 10%, half of best and 50% yes were carried over. They are not tuned for Nemotron.
7. **File size:** `bot/connector.py` (830 lines) and `bot/engines/katie.py` (779) are clearly over the ~500-line rule. Both were already that size. They are not split here.
