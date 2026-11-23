# Tech — bots (Hackenstein connector)

## Stack

- **Python 3.12, FastAPI.** One bot entrypoint, `python -m bot`. The
  `CARTRIDGE` env var picks the persona: `cartridges/archetron.json`,
  `cartridges/elara.json`, `cartridges/caveman.json`.
- **pytest** for tests. Tests must pass before a task is done. The suite
  measured 368 tests on 2026-11-23; do not go below that.
- **Render** hosts the live connector (`hackenstein-connector`). The
  service runs `python -m bot.connector`.

## The record

- The record is a JSONL file (`k-record.jsonl`) in the service data dir.
- On boot, `seed_live_record` copies the Frankenstein seed into an empty
  data dir, then `boot_connector` runs `curator_file()`. A fresh boot
  rebuilds the record from seed.
- Render free tier has no persistent disk. A sleep/wake cycle rebuilds
  the record from seed. **There is no delete/revoke endpoint.** The only
  write paths are `/chat` (records turns) and `/curator/file` (files
  folders). Do not hand-edit a database; there is no database to edit.
- The seed is KIDs 1–29: 27 Frankenstein entries (MATURE 8) plus the two
  biography records (KIDs 28–29, MATURE 8). **Do not touch those.**

## The model layer

- Per-part models: talk/persona, ELLE, and Watson each get their own
  model, set by env, falling back to the default. One provider class
  instantiated per part; a reply names the model that actually answered
  that part.
- Where a judgment call is needed beyond counting, the ambiguity goes
  to the model, along with all the deterministic findings, so the model
  can make the decision. Use free NVIDIA models for this — NOT Jev and
  NOT Jebadiah; the Jev direction was cancelled Nov 23. The kind of
  model is called a "System One" model, a decision model: it makes a
  fast decision inside a software flow and returns a typed answer with
  a probability instead of prose. The experimental NVIDIA one like Jev
  is CLM-8B, Stanford and NVIDIA, Apache-2.0, open weights, with a
  TypeSafe-compatible API. NVIDIA free tier: build.nvidia.com, 40
  requests per minute, no credit card, base URL
  `https://integrate.api.nvidia.com/v1`, OpenAI-compatible. Stack the
  questions in tiers: first a percentage on each choice, next the best
  option or the top two, last a yes or no. Use ALL the question types
  available, make the engine as robust as possible.
- Keys go in env vars, never in chat, never in code.

## Boundaries

- Do not redesign settled architecture. Do not invent unresolved schemas,
  thresholds, or policy — build up to the boundary cleanly and stop,
  asking one precise question if genuinely blocked.
- Do not deploy to Netlify. Do not touch the RAG vs ERIE demo or the
  info repo. Do not record new chat turns in the live connector except
  where an OCME explicitly orders a test turn.
- Do not build the knowledge graph. Long-term, not now.
- Do not use the deterministic noun-puller as the starting point for
  subject-finding. The case crawler method is the starting point.
