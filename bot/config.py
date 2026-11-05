"""Configuration for the VOLSHi bots (ARCHETRON + Elara, one codebase).

Env only, no secrets in code. Secrets are read from the environment
(or a local .env file that is never committed). Nothing here logs a
secret, prints a secret, or returns a secret. A missing DISCORD_TOKEN
is a clean, named failure: "DISCORD_TOKEN not set" — never a
traceback leak.

Defaults are the forge defaults: MODEL_PROVIDER=meta,
MODEL_NAME=muse-spark-1.3-contributor. A cartridge may suggest a
different model, but .env wins — the cartridge is a default, not an
override of the operator's choice.

One codebase, two personas: CARTRIDGE picks which one this copy
runs (cartridges/archetron.json or cartridges/elara.json). The data
dir is per-persona — data/<slug>/ — so the two bots never share a
K-record. DATA_DIR overrides the base (default "data").
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Config:
    # Secrets are repr=False: they must never appear in a repr, log,
    # or traceback, even by accident.
    discord_token: str = field(repr=False)
    model_provider: str = "meta"  # "meta" (default) or "openrouter"
    model_name: str = "muse-spark-1.3-contributor"
    model_api_key: str = field(default="", repr=False)
    meta_model_api_url: str = ""
    cartridge_path: Path = Path("cartridges/archetron.json")
    log_file: Path = Path("logs/bot.log")
    data_dir: Path = Path("data")
    max_reply_chars: int = 600
    ambient_channels: tuple[str, ...] = ("volvabard", "general")
    # Join greetings only: this flag gates on_member_join greetings
    # and nothing else (decoupled 2026-11-05 — the Members intent
    # itself is requested unconditionally in bot.py, because the
    # member cache is what makes "@Name" resolve to a real
    # mention). The portal toggle must be on — Darren reports it
    # is on for both bots — or startup fails with
    # PrivilegedIntentsRequired. Off by default: no join greetings
    # unless AMBIENT_JOIN_GREET=1.
    join_greet: bool = False


def load_dotenv(path: Path) -> None:
    """Minimal .env loader (stdlib only). KEY=VALUE, # comments, quotes
    stripped. Never overwrites a real environment variable."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


class ConfigError(Exception):
    """Raised for a missing or invalid configuration value."""


def load_config(env_path: Path | None = None) -> Config:
    """Load and validate configuration. Raises ConfigError with a
    plain-language message; callers print it and exit cleanly."""
    if env_path is None:
        env_path = Path(__file__).resolve().parent.parent / ".env"
    load_dotenv(env_path)

    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise ConfigError("DISCORD_TOKEN not set")

    provider = os.environ.get("MODEL_PROVIDER", "meta").strip().lower()
    if provider not in ("openrouter", "meta"):
        raise ConfigError(
            f"MODEL_PROVIDER must be 'openrouter' or 'meta', got {provider!r}"
        )

    if provider == "openrouter":
        model = os.environ.get(
            "MODEL_NAME", "meta/muse-glimmer-30b"
        ).strip()
        key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not key:
            raise ConfigError(
                "OPENROUTER_API_KEY not set "
                "(MODEL_PROVIDER=openrouter; see .env.example)"
            )
        meta_url = ""
    else:
        # Meta route, verified 2026-11-05 (dev.meta.ai): base URL
        # https://api.meta.ai/v1, Chat Completions, OpenAI-compatible.
        # Key from https://dev.meta.ai/api-keys — never paste it in
        # chat, put it straight in .env as META_MODEL_API_KEY.
        model = os.environ.get("MODEL_NAME", "muse-spark-1.3-contributor").strip()
        key = (
            os.environ.get("META_MODEL_API_KEY", "").strip()
            or os.environ.get("MODEL_API_KEY", "").strip()
        )
        if not key:
            raise ConfigError(
                "META_MODEL_API_KEY not set "
                "(MODEL_PROVIDER=meta; get a key at "
                "https://dev.meta.ai/api-keys)"
            )
        meta_url = os.environ.get(
            "META_MODEL_API_URL", "https://api.meta.ai/v1/chat/completions"
        ).strip()

    base = Path(__file__).resolve().parent.parent
    cartridge = Path(
        os.environ.get("CARTRIDGE", "cartridges/archetron.json")
    )
    if not cartridge.is_absolute():
        cartridge = base / cartridge
    log_file = Path(os.environ.get("LOG_FILE", "logs/bot.log"))
    data_dir = Path(os.environ.get("DATA_DIR", "data"))
    ambient = tuple(
        name.strip().lower()
        for name in os.environ.get(
            "AMBIENT_CHANNELS", "volvabard,general"
        ).split(",")
        if name.strip()
    ) or ("volvabard", "general")
    join_greet = os.environ.get("AMBIENT_JOIN_GREET", "").strip() in (
        "1", "true", "yes", "on",
    )
    return Config(
        discord_token=token,
        model_provider=provider,
        model_name=model,
        model_api_key=key,
        meta_model_api_url=meta_url,
        cartridge_path=cartridge,
        log_file=log_file,
        data_dir=data_dir,
        ambient_channels=ambient,
        join_greet=join_greet,
    )
