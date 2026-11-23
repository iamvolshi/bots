# REPORT: OCME-003, Curator subject-finding on the case crawler method

Branch `feat/curator-case-crawler`, off bots main `c0c9936`. Not pushed to
main (Kiro's standing rule); Render deploys after Darren merges.

## What changed

| File | Change |
|---|---|
| `bot/engines/curator_cases.py` (new) | The case crawler method: user turns only, newest first, 100-turn budget; EXPLICIT (named by the user) or GREY (inferred from the flow); shade counted; case file on the skill's template, dated pointers |
| `bot/engines/curator_judge.py` (new) | CLM-8B judge (System One, `POST <CLM_BASE_URL>/v1/systemone`), three tiers: choice + score (a percentage on each), choice (best or top two), noul (yes/no) per survivor |
| `bot/engines/curator.py` | `subjects()` is now the case crawler; docstring has the new rule; folders refile when a case file changes |
| `bot/connector.py` | Curator files after every `/chat` turn; holds the judge (`CLM_BASE_URL`, `CLM_API_KEY` optional); `/curator/file` reports status and shade |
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
- CLM-8B live: no CLM server is set (`CLM_BASE_URL`). Tiers proven against a
  stub transport only. With none set, inferred subjects stay GREY, marked
  "not judged". Jev and Jebadiah were dropped (cancelled Nov 23, tech.md).

## Flags (skill vs build, Darren's call)

1. Shade: the skill says 9 is black and "by the eighth support it is
   black". Built as: opening instance = 1, each independent support +1,
   so 8 supports = 9. A GREY case at 8-9 is "fact" (the skill's working
   name).
2. Inferred candidates are words the user repeats across two or more
   distinct turns. That is the continuity rule, but its candidates are
   words; CLM-8B decides which are cases. Without it the list is noisier.
3. Named subjects come from the user's own cue words ("about X", "I like
   X"). A question with no cue ("Did he have a dog?") is only inferred.
5. NVIDIA hosting: tech.md says the NVIDIA free tier
   (`https://integrate.api.nvidia.com/v1`, OpenAI-compatible). Read live
   2026-11-23: CLM-8B is not in that model list, and CLM-8B is not a chat
   model. It is served by `clm-serve` (Contrastive-LM/CLM, needs a GPU for
   its Qwen3-8B encoder). The judge takes any System One URL; where it is
   hosted is Darren's call.
6. CLM-8B's own published evals say it is not calibrated and rarely
   abstains. The tier cut-offs (10%, half of best, 50% yes) were not tuned
   against it.
4. `bot/connector.py` (830 lines) and `bot/engines/katie.py` (779) were
   already over the ~500-line rule; not split here.
