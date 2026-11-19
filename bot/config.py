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


# -- model routes ----------------------------------------------------
#
# A route is one provider + model + key + endpoint, read from the env.
# Four providers, each a branch below; anything else is refused. Keys
# come from the env only and are repr=False.
#
#   meta        META_MODEL_API_KEY (or MODEL_API_KEY), META_MODEL_API_URL,
#               model default muse-spark-1.3-contributor
#   openrouter  OPENROUTER_API_KEY, model default meta/muse-glimmer-30b
#   subq        SUBQ_API_KEY, SUBQ_MODEL (REQUIRED: the chat model id
#               comes from the SubQ console, none is guessed),
#               SUBQ_BASE_URL default https://api.subq.ai/v1
#   mercury     INCEPTION_API_KEY, MERCURY_MODEL default mercury-3,
#               INCEPTION_BASE_URL default https://api.inceptionlabs.ai/v1
#               (shape from volshi-ai/trifecta service/mercury_client.py)
#   nvidia      NVIDIA_API_KEY, NVIDIA_MODEL (REQUIRED: the model id
#               comes from build.nvidia.com, none is guessed),
#               NVIDIA_BASE_URL default https://integrate.api.nvidia.com/v1

PROVIDERS = ("meta", "openrouter", "subq", "mercury", "nvidia")
META_DEFAULT_URL = "https://api.meta.ai/v1/chat/completions"
SUBQ_DEFAULT_BASE = "https://api.subq.ai/v1"
INCEPTION_DEFAULT_BASE = "https://api.inceptionlabs.ai/v1"
NVIDIA_DEFAULT_BASE = "https://integrate.api.nvidia.com/v1"
# SubQ Snap answers with probabilities, no text: a decision model,
# never a voice.
DECISION_ONLY_MODELS = frozenset({"subq-snap-preview"})


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    api_key: str = field(repr=False)
    url: str = ""

    def public(self) -> dict:
        """What may be shown: provider and model, never the key."""
        return {"provider": self.provider, "model": self.model}


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def route_for(provider: str, model: str = "") -> Route:
    """Resolve one provider + model from the env. Raises ConfigError
    naming the missing or invalid setting; never guesses."""
    provider = (provider or "").strip().lower()
    model = (model or "").strip()
    if provider == "meta":
        model = model or "muse-spark-1.3-contributor"
        key_name = "META_MODEL_API_KEY"
        key = _env("META_MODEL_API_KEY") or _env("MODEL_API_KEY")
        url = _env("META_MODEL_API_URL") or META_DEFAULT_URL
        hint = " (MODEL_PROVIDER=meta; get a key at https://dev.meta.ai/api-keys)"
    elif provider == "openrouter":
        model = model or "meta/muse-glimmer-30b"
        key_name = "OPENROUTER_API_KEY"
        key = _env("OPENROUTER_API_KEY")
        url = ""
        hint = " (MODEL_PROVIDER=openrouter; see .env.example)"
    elif provider == "subq":
        model = model or _env("SUBQ_MODEL")
        if not model:
            raise ConfigError(
                "SUBQ_MODEL not set (the SubQ chat model id comes from "
                "the SubQ console; none is guessed)"
            )
        if model.lower() in DECISION_ONLY_MODELS:
            raise ConfigError(
                f"SUBQ_MODEL {model!r} is a decision model (probabilities, "
                "no text) and can never be a voice"
            )
        key_name = "SUBQ_API_KEY"
        key = _env("SUBQ_API_KEY")
        url = (_env("SUBQ_BASE_URL") or SUBQ_DEFAULT_BASE).rstrip("/") + "/chat/completions"
        hint = " (provider subq)"
    elif provider == "mercury":
        model = model or _env("MERCURY_MODEL") or "mercury-3"
        key_name = "INCEPTION_API_KEY"
        key = _env("INCEPTION_API_KEY")
        url = (_env("INCEPTION_BASE_URL") or INCEPTION_DEFAULT_BASE).rstrip("/") + "/chat/completions"
        hint = " (provider mercury)"
    elif provider == "nvidia":
        model = model or _env("NVIDIA_MODEL")
        if not model:
            raise ConfigError(
                "NVIDIA_MODEL not set (the model id comes from "
                "build.nvidia.com; none is guessed)"
            )
        key_name = "NVIDIA_API_KEY"
        key = _env("NVIDIA_API_KEY")
        url = (_env("NVIDIA_BASE_URL") or NVIDIA_DEFAULT_BASE).rstrip("/") + "/chat/completions"
        hint = " (provider nvidia)"
    else:
        raise ConfigError(
            f"MODEL_PROVIDER must be one of {', '.join(PROVIDERS)}, got {provider!r}"
        )
    if not key:
        raise ConfigError(f"{key_name} not set{hint}")
    return Route(provider=provider, model=model, api_key=key, url=url)


# Register -> route (Frankenstein's Book / Movie switch). Config, not
# code: read from the env when the connector boots, so a .env edit and
# a connector restart flips it, with no rebuild.
#   MOVIE_PROVIDER / MOVIE_MODEL  default: meta, Spark contributor
#                                 (Movie is Spark by the order; it does
#                                 not follow MODEL_PROVIDER).
#   BOOK_PROVIDER                 mercury or subq. NO DEFAULT.
#   BOOK_MODEL                    optional; else the provider's own
#                                 model setting (MERCURY_MODEL / SUBQ_MODEL).
#   YOUNG_FRANKENSTEIN_PROVIDER   REQUIRED, no default.
#   YOUNG_FRANKENSTEIN_MODEL      REQUIRED, no default: the model is
#                                 Darren's pick, never guessed. Unset,
#                                 the register's turns are refused (503).
REGISTERS = ("movie", "book", "young-frankenstein")
BOOK_PROVIDERS = ("mercury", "subq")


def register_route(register: str) -> Route:
    """The route one register position points at. ConfigError names
    the missing setting; there is no fallback to the other register."""
    if register == "movie":
        return route_for(_env("MOVIE_PROVIDER") or "meta", _env("MOVIE_MODEL"))
    if register == "book":
        provider = _env("BOOK_PROVIDER").lower()
        if not provider:
            raise ConfigError(
                "BOOK_PROVIDER not set (mercury or subq; Book has no default)"
            )
        if provider not in BOOK_PROVIDERS:
            raise ConfigError(
                f"BOOK_PROVIDER must be mercury or subq, got {provider!r}"
            )
        return route_for(provider, _env("BOOK_MODEL"))
    if register == "young-frankenstein":
        provider = _env("YOUNG_FRANKENSTEIN_PROVIDER").lower()
        if not provider:
            raise ConfigError(
                "YOUNG_FRANKENSTEIN_PROVIDER not set (Young Frankenstein has no default)"
            )
        model = _env("YOUNG_FRANKENSTEIN_MODEL")
        if not model:
            raise ConfigError(
                "YOUNG_FRANKENSTEIN_MODEL not set (Young Frankenstein's model is "
                "not picked; none is guessed)"
            )
        if provider not in PROVIDERS:
            raise ConfigError(
                f"YOUNG_FRANKENSTEIN_PROVIDER must be one of {', '.join(PROVIDERS)}, got {provider!r}"
            )
        return route_for(provider, model)
    raise ConfigError(f"register must be one of {', '.join(REGISTERS)}, got {register!r}")


# ELLE's judgment route: the model that judges each new lesson candidate
# (CONCLUDED / REJECTED / GRAY) before it becomes a lesson. Config, not
# code, like the register routes.
#   ELLE_PROVIDER  one of PROVIDERS. Unset: ELLE runs rules-only (no
#                  judgment call), and boot warns. Never guessed.
#   ELLE_MODEL     REQUIRED once ELLE_PROVIDER is set. Never guessed.


def elle_route() -> Route | None:
    """The route ELLE's judgment call runs on, or None when ELLE_PROVIDER
    is unset (rules-only ELLE). A set but bad route is a ConfigError naming
    the setting: an unknown provider, a missing or blank model, a missing key."""
    raw_provider = os.environ.get("ELLE_PROVIDER")
    if raw_provider is None or raw_provider == "":
        return None
    # Set but blank, or padded: refused, never read as unset or trimmed into a guess.
    if raw_provider != raw_provider.strip() or not raw_provider.strip():
        raise ConfigError(f"ELLE_PROVIDER has whitespace: {raw_provider!r}")
    provider = raw_provider.lower()
    if provider not in PROVIDERS:
        raise ConfigError(
            f"ELLE_PROVIDER must be one of {', '.join(PROVIDERS)}, got {provider!r}"
        )
    model = os.environ.get("ELLE_MODEL", "")
    if not model.strip():
        raise ConfigError("ELLE_MODEL not set (ELLE's judgment model is never guessed)")
    if any(ch.isspace() for ch in model):
        raise ConfigError(f"ELLE_MODEL has whitespace: {model!r}")
    return route_for(provider, model)

def load_config(env_path: Path | None = None) -> Config:
    """Load and validate configuration. Raises ConfigError with a
    plain-language message; callers print it and exit cleanly."""
    if env_path is None:
        env_path = Path(__file__).resolve().parent.parent / ".env"
    load_dotenv(env_path)

    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise ConfigError("DISCORD_TOKEN not set")

    # Meta route, verified 2026-11-05 (dev.meta.ai): base URL
    # https://api.meta.ai/v1, Chat Completions, OpenAI-compatible.
    # Keys go straight in .env, never in chat. subq and mercury are
    # the two sockets added 2026-11-17 (see route_for).
    route = route_for(
        os.environ.get("MODEL_PROVIDER", "meta"), _env("MODEL_NAME")
    )
    provider, model, key = route.provider, route.model, route.api_key
    meta_url = route.url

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
