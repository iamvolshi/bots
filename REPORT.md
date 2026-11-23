# REPORT: OCME-003, Curator subject-finding on the case crawler method

Branch `feat/curator-case-crawler`, off bots main `c0c9936`. Not pushed to
main (Kiro's standing rule); Render deploys after Darren merges.

## What changed

| File | Change |
|---|---|
| `bot/engines/curator_cases.py` (new) | The case crawler method: user turns only, newest first, 100-turn budget; EXPLICIT (named by the user) or GREY (inferred from the flow); shade counted; case file on the skill's template, dated pointers |
| `bot/engines/curator_jev.py` (new) | Jev judge, three tiers: choice + score (a percentage on each), choice (best or top two), noul (yes/no) per survivor |
| `bot/engines/curator.py` | `subjects()` is now the case crawler; docstring has the new rule; folders refile when a case file changes |
| `bot/connector.py` | Curator files after every `/chat` turn; holds the judge (`TYPESAFE_API_KEY`, or `JEV_URL` for Jebadiah); `/curator/file` reports status and shade |
| `skills/transcript-case-crawler/SKILL.md` (new) | The spec, next to the work |
| tests | `tests/test_curator.py` rewritten (20 tests); four old tests that pinned 29 corpus folders now pin zero |

Scope guard: the Curator reads only `subject == "turn"`, `role == "user"`.
A source, a folder, an ELLE question or bookkeeping is never read, so the
corpus can never file a folder.

## Live record

| When | Entries | Folders |
|---|---|---|
| Before (read 2026-11-23) | 58 (KIDs 1-58) | 29, KIDs 30-58, all `curator-folder-frankenstein-*`, WILD 5 |
| After redeploy | not yet read: waits on the merge | expected 0 |

## Tests

379 passed (floor 368). `python -m compileall bot` clean.
The dog: "Tell me about Frankenstein's dog?" files `curator-folder-dog`,
EXPLICIT, shade 1, entry "curious, asked about Frankenstein's dog";
"I like dogs" refiles it at shade 2 with "opinion on dogs". The corpus
saying "dog" files nothing. Proven in tests, not live.

## Unproven

- Live record at 29 after redeploy (needs the merge and Render).
- The live dog turn (step 6; a test turn, the only one allowed).
- Jev live: no `TYPESAFE_API_KEY` on this machine. Tiers proven against a
  stub transport only. With no key, inferred subjects stay GREY, marked
  "not judged".

## Flags (skill vs build, Darren's call)

1. Shade: the skill says 9 is black and "by the eighth support it is
   black". Built as: opening instance = 1, each independent support +1,
   so 8 supports = 9. A GREY case at 8-9 is "fact" (the skill's working
   name).
2. Inferred candidates are words the user repeats across two or more
   distinct turns. That is the continuity rule, but its candidates are
   words; Jev decides which are cases. Without Jev it is noisier.
3. Named subjects come from the user's own cue words ("about X", "I like
   X"). A question with no cue ("Did he have a dog?") is only inferred.
4. `bot/connector.py` (830 lines) and `bot/engines/katie.py` (779) were
   already over the ~500-line rule; not split here.
