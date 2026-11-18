"""The three masks on one shared entity (the connector only).

Darren's doctrine: "Persona is just what mask you prefer to talk to the
entity with. The entity holds the record. It's all shared everything."

One EngineLoop, one data dir (DATA_DIR / "entity"), one record, one ELLE.
A mask is chosen per turn and picks only the voice and the model route.
There is no per-mask filtering of the record, the lessons or the history.

Routes per mask, from the environment, never guessed, no fallback to
another mask's route:
- A mask with registers (Frankenstein): its register's route,
  config.register_route (MOVIE_* / BOOK_*), as before.
- Any other mask: <SLUG>_PROVIDER / <SLUG>_MODEL, e.g. ELARA_PROVIDER,
  ARCHETRON_PROVIDER. No default: unset, the mask's turns are refused.

The Discord bot path (bot/bot.py, config.load_config, CARTRIDGE) does not
use this module.
"""
from __future__ import annotations

import os
from pathlib import Path

from .config import ConfigError, Route, register_route, route_for
from .persona import Persona, load_cartridge

# The masks the connector serves, in this order.
MASK_CARTRIDGES = ("frankenstein.json", "elara.json", "archetron.json")
# The one shared data dir under DATA_DIR: the entity's, not a persona's.
ENTITY_DIR = "entity"


def load_masks(cartridge_dir: Path) -> tuple[Persona, ...]:
    """All three cartridges. Raises OSError / ValueError on a bad one."""
    masks = tuple(load_cartridge(Path(cartridge_dir) / name) for name in MASK_CARTRIDGES)
    names = [m.name for m in masks]
    if len(set(names)) != len(names):
        raise ValueError(f"mask names must differ, got {names}")
    return masks


def env_prefix(mask: Persona) -> str:
    """ELARA, ARCHETRON: the env prefix of a mask's own route."""
    return mask.slug.upper().replace("-", "_")


def mask_route(mask: Persona, register: str | None) -> Route:
    """The route one turn of `mask` runs on. ConfigError names the
    missing setting; there is no default and no fallback."""
    if mask.register_prompts:
        if register is None:
            raise ConfigError(f"{mask.name} needs a register")
        return register_route(register)
    prefix = env_prefix(mask)
    provider = os.environ.get(f"{prefix}_PROVIDER", "").strip().lower()
    if not provider:
        raise ConfigError(
            f"{prefix}_PROVIDER not set (the {mask.name} mask has no default model)"
        )
    return route_for(provider, os.environ.get(f"{prefix}_MODEL", "").strip())


def loop_default_route() -> Route:
    """MODEL_PROVIDER / MODEL_NAME: reported in /models `default` only.
    No connector turn runs on it."""
    return route_for(
        os.environ.get("MODEL_PROVIDER", "meta"),
        os.environ.get("MODEL_NAME", "").strip(),
    )
