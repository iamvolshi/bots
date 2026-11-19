"""The mask the connector serves on the one shared entity (the connector only).

Darren's doctrine: "Persona is just what mask you prefer to talk to the
entity with. The entity holds the record. It's all shared everything."

One mask, three voices (Nov 19): Frankenstein, with the registers Book,
Movie and Young Frankenstein. The Elara and ARCHETRON masks are cut from
the connector; their cartridges stay for the Discord bots.

One EngineLoop, one data dir (DATA_DIR / "entity"), one record, one ELLE.
A register is chosen per turn and picks only the voice and the model
route. There is no per-register filtering of the record, the lessons or
the history.

Routes come from the environment, never guessed, no fallback to another
register's route: config.register_route (MOVIE_* / BOOK_* /
YOUNG_FRANKENSTEIN_*).

The Discord bot path (bot/bot.py, config.load_config, CARTRIDGE) does not
use this module.
"""
from __future__ import annotations

import os
from pathlib import Path

from .config import ConfigError, Route, register_route, route_for
from .persona import Persona, load_cartridge

# The masks the connector serves, in this order.
MASK_CARTRIDGES = ("frankenstein.json",)
# The one shared data dir under DATA_DIR: the entity's, not a persona's.
ENTITY_DIR = "entity"
# The per-persona data dirs from before the shared entity, including the
# cut masks: their records are not loaded, and boot says so.
LEGACY_SLUGS = ("frankenstein", "elara", "archetron")


def load_masks(cartridge_dir: Path) -> tuple[Persona, ...]:
    """The served cartridges. Raises OSError / ValueError on a bad one,
    or on a served mask without registers (every route is a register's)."""
    masks = tuple(load_cartridge(Path(cartridge_dir) / name) for name in MASK_CARTRIDGES)
    names = [m.name for m in masks]
    if len(set(names)) != len(names):
        raise ValueError(f"mask names must differ, got {names}")
    for m in masks:
        if not m.register_prompts:
            raise ValueError(f"mask {m.name} has no register_prompts; the connector routes by register")
    return masks


def mask_route(mask: Persona, register: str | None) -> Route:
    """The route one turn of `mask` runs on. ConfigError names the
    missing setting; there is no default and no fallback."""
    if not mask.register_prompts:
        raise ConfigError(f"{mask.name} has no registers; the connector routes by register")
    if register is None:
        raise ConfigError(f"{mask.name} needs a register")
    return register_route(register)


def loop_default_route() -> Route:
    """MODEL_PROVIDER / MODEL_NAME: reported in /models `default` only.
    No connector turn runs on it."""
    return route_for(
        os.environ.get("MODEL_PROVIDER", "meta"),
        os.environ.get("MODEL_NAME", "").strip(),
    )
