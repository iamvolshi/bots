# Structure — bots (Hackenstein connector)

## Layout principles

- One clear responsibility per file. Files that change together live together. Split by responsibility, not by technical layer.
- **No god files: nothing over ~500 lines.** If a unit would exceed it, split it. A small overage on a single-concept file stays; a file holding more than one concept splits.
- Contracts and interfaces come before implementations.

## Modules

- **Engines** (`bot/engines/`): `katie.py` (the record), `erie.py`
  (retrieval with provenance), `elle.py` + `elle_judgment.py` +
  `elle_questions.py` (the learning loop), `curator.py` (the curiosity
  engine), `tempe.py` (the clock), `kid.py` (KID handling).
- **Connector** (`bot/connector.py`): the live service. Routes
  `GET /health`, `/entries`, `/belief-pool`, `/chain`, `/models`,
  `/kidmap`, `/lessons`, `/questions`, `/record/{id}`; `POST /chat`,
  `/ask`, `/curator/file`, `/curator/ask`.
- **Bot** (`bot/bot.py`, `bot/__main__.py`): the entrypoint, one
  cartridge per persona.
- **Config** (`bot/config.py`): env-driven settings, per-part models.
- **Cartridges** (`cartridges/`): one JSON per persona — archetron,
  elara, caveman.
- **Seeds** (`seeds/`): the Frankenstein seed data.
- **Tests** (`tests/`): pytest. The suite measured 368 tests on
  2026-11-23.

## Repo

- `.kiro/` at the repo root holds specs, hooks, and steering. Never gitignore it.
- The repo carries an open-source license (MIT, matching the author's other public repos).
- Pre-existing code incorporated into this project must be disclosed in the repo — it is the author's own prior work, built before the window, disclosed per the Kiroween rules.
- Work happens on `main`. Kiro's standing rule is never push to main; it pushes a feature branch instead, and the merge to main is what triggers the Render deploy.
