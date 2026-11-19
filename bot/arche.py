"""ARCHE — minimal honest boot.

What ARCHE is here: the director that consumes a cartridge ONCE
at boot and owns live state after. That is the whole contract in
this repo, and it is labelled MINIMAL, not the real engine:
- The real ARCHEngine is volshi-ai/ARCHEE (Python FastAPI,
  ARCHEngine.boot(), registry Brunel only, CartridgeDescriptor
  0.4.0, POST /public/chat, in-memory sessions, no exit-append,
  no CLI). It cannot run inside this bot as-is, and its boot takes
  a 0.4.0 descriptor the forge does not emit.
- This boot takes the cartridge the loader already read (flat
  Discord JSON or CHIMERA 0.6.0 — see bot/persona.py), builds the
  engine loop, births or reloads the kernel KID, verifies the
  K-record chain, reads the record back (resume), and hands the
  live loop to the Discord client. After boot, the cartridge file
  is never re-read: live state is the loop's, not the file's.
- The exit-append contract the real engine lacks is implemented
  here (EngineLoop.exit_append): shutdown appends a session
  record; the next boot reads it back.

What is NOT here: no registry, no FastAPI, no 0.4.0 descriptor
translation, no model routing — the model call stays in bot.py.
When the real engine grows a boot the bots can call, this module
is the socket it plugs into: same shape (persona in, live loop
out, resume summary attached).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from .engines import EngineLoop, ResumeInfo
from .engines.katie import KatieError  # noqa: F401  (re-exported: boot failure)
from .persona import Persona


@dataclass
class ArcheBoot:
    """Everything boot produced: the live loop + what it resumed."""

    persona: Persona
    loop: EngineLoop
    resume: ResumeInfo
    data_dir: Path

    def log_summary(self, logger: logging.Logger) -> None:
        logger.info(
            "arche boot: persona=%s source=%s kid=%s turns=%d "
            "lessons=%d chain=%s torn_dropped=%d sessions=%d",
            self.persona.name,
            self.persona.source,
            self.resume.kid,
            self.resume.turns_total,
            len(self.resume.lessons),
            self.resume.chain_detail,
            self.resume.torn_dropped,
            self.resume.sessions,
        )


def boot_arche(
    persona: Persona, data_dir: Path, logger: logging.Logger,
    elle_judge=None,
) -> ArcheBoot:
    """Boot ARCHE once: cartridge in, live loop out.

    Raises KatieError if the K-record fails verification — fail
    closed, never boot on a tampered record.
    """
    # `elle_judge`: ELLE's judgment (engines/elle_judgment.py); None runs rules-only.
    loop = EngineLoop(data_dir=data_dir, elle_judge=elle_judge)
    resume = loop.boot()
    boot = ArcheBoot(
        persona=persona, loop=loop, resume=resume, data_dir=data_dir
    )
    boot.log_summary(logger)
    if resume.turns_total:
        logger.info(
            "resumed %d prior turns across %d channel(s); "
            "last tick %d",
            resume.turns_total,
            len(resume.channels),
            resume.last_tick,
        )
    if resume.torn_dropped:
        logger.warning(
            "dropped %d torn K-record line(s) from a crashed append",
            resume.torn_dropped,
        )
    return boot
