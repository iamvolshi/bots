# REPORT: OCME-001-hack, the Curator judge's model is an env var

Branch `feat/judge-model-env`, off bots main `35d5fe9` (the Curator case
crawler, its judge and its own filing thread, OCME-003/003a/003b). Not
merged: the merge happens after verification.

## What changed

| File | Change |
|---|---|
| `bot/engines/curator_judge.py` | Model from `NIM_MODEL`; `DEFAULT_MODEL = "nvidia/nemotron-3.5-bolt-e4b"` only when unset; `judge_from_env` passes it through; the judge's `name` is the model id; `TierFailed` reads "tier N: cause" on one line (200 chars max); docstring names the env var and the default |
| `bot/engines/curator_cases.py` | The "not judged" line carries the reason (one line, needed: the line is written here) |
| `bot/connector.py`, `bot/curator_worker.py`, `bot/engines/curator.py` | Comments only: "Nemotron 3 Ultra" replaced by the env var |
| `tests/test_curator.py` | Bolt default, `NIM_MODEL` swap, reasons in every failure path, 2 new tests |

Tiers, strict JSON parsing, the failed-tier fallback, the filing rule, shade
counting and the record are unchanged.

## Model and endpoint

| Env var | Value |
|---|---|
| `NIM_MODEL` | default `nvidia/nemotron-3.5-bolt-e4b` (the only model id in `curator_judge.py`) |
| `NIM_BASE_URL` | default `https://integrate.api.nvidia.com/v1`, `POST .../chat/completions` |
| `NIM_API_KEY` | env only; turns the judge on |

Case files now read "judged by nvidia/nemotron-3.5-bolt-e4b", or, on a failed
tier, for example: "not judged (nvidia/nemotron-3.5-bolt-e4b failed:
TierFailed: tier 2: JudgeError: the message is not one JSON object)".

## Tests

391 passed (floor 389). Stub transport: three tiers narrowing, top two kept,
a fenced reply, prose fails, five out-of-shape replies, a failed tier 3 keeps
tier 2's standing, transport down, the reason in the case file, a long cause
stays one short line, `NIM_MODEL` swaps the model. The dog test passes.

## Live (2026-11-24, NVIDIA endpoint, default model, `NIM_MODEL` unset)

Tiers, on three turns about a greenhouse, the weather and "sadly":

| Tier | Bolt answered | Time |
|---|---|---|
| 1 choice + score | greenhouse 0.8, sadly 0.05, weather 0.1, none 0.05; lasting 2 | 1.23 s |
| 2 choice | greenhouse 0.6, weather 0.3, none 0.1: top two kept | 1.30 s |
| 3 noul | greenhouse 0.9, weather 0.7 | 0.54 s |

Result: greenhouse and weather judged cases, "sadly" dropped. Every reply
parsed strictly; 0 reasoning tokens.

Potato, end to end through the Curator thread (two `/chat` turns, chat
reply stubbed): "We had potato soup tonight", "The potato harvest was small
this year". Replies came back in 0.07 s and 0.06 s. Bolt: tier 1 potato 1.0,
lasting 0.0; tier 3 yes 0.0. The judge dropped potato: no folder, no error.

## Other model ids found, left alone

- `cartridges/archetron.json`: `"model_name": "nvidia/nemotron-3.5-bolt-e4b"` (ARCHETRON's persona model, a config file).
- `tests/test_bot.py:61` asserts that cartridge value.
- `bot/model.py:3, 151`: comments naming Nemotron 3.5 Bolt.

## Unproven

- Live on Render: `NIM_API_KEY` (and `NIM_MODEL`, if not Bolt) must be set on `hackenstein-connector`; not checked from here.
- Why Ultra failed on Nov 24: not re-run. The next failure names its tier and cause.
