"""Logging for the VOLSHi bots. Metadata only, never message content.

What is logged: timestamp, guild/channel/user ids, trigger type,
model provider and name, reply length, latency, errors. What is NOT
logged: message text, tokens, API keys, or any secret. The log file
lives under logs/ (gitignored) and rotates at 1 MB, 3 backups.
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "bots"


def setup_logging(log_file: Path) -> logging.Logger:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    handler = RotatingFileHandler(
        log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    logger.addHandler(handler)
    # Also log to the console, so a failure shows in the PowerShell
    # window instead of hiding in the log file (Darren, Nov 5: the
    # silent-failure / log-digging flow was "some clunky shit").
    console = logging.StreamHandler()
    console.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    logger.addHandler(console)
    logger.propagate = False
    return logger
