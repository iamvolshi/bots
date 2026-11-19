"""Entry point: python -m bot

One entrypoint, CARTRIDGE picks the persona (ARCHETRON or Elara).
ARCHE boots once at startup: cartridge consumed, KID born or
reloaded, K-record chain verified, prior turns resumed.

--dry-run validates config + cartridge + K-record without
connecting to Discord, and prints the boot summary (KID, turns
resumed, lessons, tick). A missing DISCORD_TOKEN prints
"DISCORD_TOKEN not set" and exits 2 — no traceback, no secret.
A tampered K-record refuses to boot (fail closed) and exits 3.

Config is loaded BEFORE discord is imported, so a missing token
fails cleanly even on a machine where discord.py is not installed yet.
"""
from __future__ import annotations

import os
import sys
from dataclasses import replace

from .arche import boot_arche
from .config import ConfigError, load_config
from .engines.katie import KatieError
from .logging_setup import setup_logging
from .persona import load_cartridge


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    dry_run = "--dry-run" in args
    try:
        config = load_config()
        persona = load_cartridge(config.cartridge_path)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"cartridge error: {exc}", file=sys.stderr)
        return 2

    # Log file: per-persona by default, LOG_FILE wins when set.
    if "LOG_FILE" not in os.environ:
        config = replace(config, log_file=config.log_file.parent / f"{persona.slug}-bot.log")
    logger = setup_logging(config.log_file)

    # ELLE's judgment route: unset runs rules-only (a warning); a set but
    # bad route stops the boot, naming the setting.
    from .engines.elle_judgment import RULES_ONLY_WARNING, judge_from_env
    try:
        elle_judge = judge_from_env(logger)
    except ConfigError as exc:
        print(f"ELLE route error: {exc}", file=sys.stderr)
        return 2
    if elle_judge is None:
        print(f"warning: {RULES_ONLY_WARNING}", file=sys.stderr, flush=True)
        logger.warning(RULES_ONLY_WARNING)

    try:
        boot = boot_arche(
            persona, config.data_dir / persona.slug, logger,
            elle_judge=elle_judge,
        )
    except KatieError as exc:
        print(f"k-record error: {exc}", file=sys.stderr)
        logger.error("k-record error: %s", exc)
        return 3

    if dry_run:
        print(
            f"dry run OK: provider={config.model_provider} "
            f"model={config.model_name} "
            f"persona={persona.name} "
            f"source={persona.source} "
            f"cartridge={config.cartridge_path} "
            f"persona_chars={len(persona.system_prompt)} "
            f"kid={boot.resume.kid} "
            f"turns_resumed={boot.resume.turns_total} "
            f"lessons={len(boot.resume.lessons)} "
            f"tick={boot.resume.last_tick} "
            f"chain={boot.resume.chain_detail} "
            f"data={boot.data_dir} "
            f"log={config.log_file}"
        )
        return 0

    # Lazy import: discord is only needed to actually run the bot.
    from .bot import VolshiBot

    logger.info(
        "starting provider=%s model=%s persona=%s kid=%s",
        config.model_provider, config.model_name, persona.name,
        boot.resume.kid,
    )
    bot = VolshiBot(config, persona, logger, engines=boot.loop)
    try:
        bot.run(config.discord_token, log_handler=None)
    except KeyboardInterrupt:
        # Ctrl+C: discord.py closes the client, which exit-appends
        # to the K-record (see VolshiBot.close). The record, not
        # the console, is where the stop is kept.
        logger.info("stopped by operator (Ctrl+C)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
