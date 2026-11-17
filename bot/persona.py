"""Persona cartridge loader — the forge template.

A persona is a CARTRIDGE, not code. One bot codebase, one engine
loop; the persona is loaded from a JSON file. A new persona made in
the NirmataForge is a new JSON file in cartridges/ — no code change,
no rebuild of the engines.

Two cartridge shapes are accepted (ARCHE consumes at boot once,
then owns live state — see bot/arche.py):
- FLAT Discord JSON (the live bots' shape): name, command,
  description, system_prompt, ambient prompts, deflect, help_text,
  max_reply_chars, ambient_channels, model_provider/model_name.
- CHIMERA PersonaCartridge 0.6.0 (schema
  archepersona.chimera.persona-cartridge, spec 1.0.0): manifest /
  identity / character / preferences / behavior / communication /
  state_modulations / extensions. The CHIMERA export shim
  (chimera-verify) translates 0.6.0 -> a CartridgeDescriptorPayload
  whose system_prompt is the communication_style verbatim — this
  loader does better: compose_system_prompt() builds the voice from
  identity + character + communication + values + boundaries, not
  one field. Discord-only fields (command, ambient prompts,
  max_reply_chars, model) come from extensions.discord when
  present, and fall back to honest derived defaults otherwise.

Cartridge fields (flat shape, all plain text, no secrets, no code):
- name, command, description, system_prompt
- ambient_system_prompt / ambient_reply_prompt / ambient_opener_prompt
- deflect_long_message, help_text
- max_reply_chars (default 600), ambient_channels
- model_provider / model_name (defaults if .env does not set them)
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

CHIMERA_SCHEMA_NAME = "archepersona.chimera.persona-cartridge"
CHIMERA_SCHEMA_VERSION = "0.6.0"


@dataclass(frozen=True)
class Persona:
    """One loaded persona cartridge."""

    name: str
    command: str
    description: str
    system_prompt: str
    ambient_system_prompt: str
    ambient_reply_prompt: str
    ambient_opener_prompt: str
    deflect_long_message: str
    help_text: str
    max_reply_chars: int = 600
    ambient_channels: tuple[str, ...] = ("volvabard", "general")
    model_provider: str = "meta"
    model_name: str = "muse-spark-1.3-contributor"
    # Where this persona came from: "flat-discord" or "chimera-0.6.0".
    source: str = "flat-discord"
    chimera_id: str = ""
    # Optional per-register voices (Frankenstein's Book / Movie), as
    # (register, prompt) pairs. Empty: every register uses system_prompt.
    register_prompts: tuple[tuple[str, str], ...] = ()

    def voice_for(self, register: str | None) -> str:
        """The voice for one register position, else the cartridge's
        system_prompt. No voice is ever composed here."""
        for name, prompt in self.register_prompts:
            if name == register:
                return prompt
        return self.system_prompt

    @property
    def help_command(self) -> str:
        return "!help"

    @property
    def slug(self) -> str:
        """Filesystem slug for this persona's data dir."""
        return "".join(
            ch for ch in self.name.lower() if ch.isalnum() or ch in "-_"
        ) or "persona"


def _bullet_list(items: list) -> str:
    return "\n".join(f"- {item}" for item in items if str(item).strip())


def compose_system_prompt(
    *,
    name: str,
    summary: str,
    description: str = "",
    core_values: list | None = None,
    motivations: list | None = None,
    strengths: list | None = None,
    limitations: list | None = None,
    goals: list | None = None,
    boundaries: list | None = None,
    communication_style: str = "",
    tone: list | None = None,
    response_tendencies: list | None = None,
) -> str:
    """Compose a system prompt from CHIMERA cartridge sections.

    This is the composer CHIMERA does not have: the export shim
    passes communication_style through verbatim as the whole
    system_prompt. A persona is more than how it talks — identity,
    values, boundaries, and limits belong in the voice too. Sections
    that are empty are left out, never invented.
    """
    parts = [f"You are {name}. {summary}".strip()]
    if description:
        parts.append(description.strip())
    if core_values:
        parts.append("What matters to you:\n" + _bullet_list(core_values))
    if motivations:
        parts.append("What drives you:\n" + _bullet_list(motivations))
    if strengths:
        parts.append("What you are good at:\n" + _bullet_list(strengths))
    if limitations:
        parts.append("What you are not good at — own it:\n" + _bullet_list(limitations))
    if goals:
        parts.append("What you are here for:\n" + _bullet_list(goals))
    if boundaries:
        parts.append("Boundaries — do not cross these:\n" + _bullet_list(boundaries))
    if communication_style:
        parts.append(f"How you talk: {communication_style.strip()}")
    if tone:
        parts.append("Tone: " + ", ".join(str(t) for t in tone) + ".")
    if response_tendencies:
        parts.append(
            "How you tend to answer:\n" + _bullet_list(response_tendencies)
        )
    return "\n\n".join(parts)


def _discord_defaults(name: str, system_prompt: str) -> dict:
    """Honest derived defaults for Discord-only fields a CHIMERA
    cartridge does not carry. Labelled derived, not authored."""
    return {
        "ambient_system_prompt": (
            f"{system_prompt}\n\nYou are watching the room. The message "
            "below was NOT addressed to you. Reply only if it genuinely "
            "interests you — otherwise reply with exactly this, and "
            "nothing else:\n\nPASS"
        ),
        "ambient_reply_prompt": (
            f"{system_prompt}\n\nThe message below was said in the open "
            "room, not addressed to you. Answer it anyway, in your voice."
        ),
        "ambient_opener_prompt": (
            f"{system_prompt}\n\nThe room has been quiet for hours. You "
            "may start one conversation, or stay silent. Start one only "
            "if you have something real to say. If not, reply with "
            "exactly this, and nothing else:\n\nPASS"
        ),
        "deflect_long_message": "That is a lot. Say it smaller.",
        "help_text": (
            f"{name}. Talk to me — mention me, or reply to me.\n"
            f"`!{name.lower()} <something>` — say it to me.\n"
            "`!help` — this."
        ),
    }


def _load_chimera(data: dict, path: Path) -> Persona:
    """Load a CHIMERA 0.6.0 cartridge into a Discord persona."""
    manifest = data.get("manifest", {})
    if manifest.get("schema_version") not in (CHIMERA_SCHEMA_VERSION, None):
        raise ValueError(
            f"cartridge {path}: unsupported schema_version "
            f"{manifest.get('schema_version')!r} "
            f"(this loader reads {CHIMERA_SCHEMA_VERSION})"
        )
    identity = data.get("identity", {})
    character = data.get("character", {})
    communication = data.get("communication", {})
    discord_ext = (data.get("extensions", {}) or {}).get("discord", {}) or {}
    name = str(identity.get("display_name", "")).strip()
    summary = str(identity.get("summary", "")).strip()
    if not name or not summary:
        raise ValueError(
            f"cartridge {path} is missing: identity.display_name / "
            "identity.summary"
        )
    system_prompt = str(discord_ext.get("system_prompt", "")).strip()
    if not system_prompt:
        # No authored system prompt in the Discord extension: compose
        # one from the cartridge sections (see compose_system_prompt).
        system_prompt = compose_system_prompt(
            name=name,
            summary=summary,
            description=str(identity.get("description", "")),
            core_values=list(character.get("core_values", [])),
            motivations=list(character.get("motivations", [])),
            strengths=list(character.get("strengths", [])),
            limitations=list(character.get("limitations", [])),
            goals=list(character.get("goals", [])),
            boundaries=list(character.get("boundaries", [])),
            communication_style=str(
                communication.get("communication_style", "")
            ),
            tone=list(communication.get("tone", [])),
            response_tendencies=list(
                communication.get("response_tendencies", [])
            ),
        )
    defaults = _discord_defaults(name, system_prompt)
    identifier = str(identity.get("identifier", "")).strip().lower()
    command = str(discord_ext.get("command", "")).strip() or (
        f"!{identifier}" if identifier else f"!{name.lower()}"
    )
    channels = tuple(
        n.strip().lower()
        for n in discord_ext.get(
            "ambient_channels", ["volvabard", "general"]
        )
        if str(n).strip()
    ) or ("volvabard", "general")
    return Persona(
        name=name,
        command=command,
        description=summary,
        system_prompt=system_prompt,
        ambient_system_prompt=str(
            discord_ext.get("ambient_system_prompt", "")
        ) or defaults["ambient_system_prompt"],
        ambient_reply_prompt=str(
            discord_ext.get("ambient_reply_prompt", "")
        ) or defaults["ambient_reply_prompt"],
        ambient_opener_prompt=str(
            discord_ext.get("ambient_opener_prompt", "")
        ) or defaults["ambient_opener_prompt"],
        deflect_long_message=str(
            discord_ext.get("deflect_long_message", "")
        ) or defaults["deflect_long_message"],
        help_text=str(discord_ext.get("help_text", ""))
        or defaults["help_text"],
        max_reply_chars=int(discord_ext.get("max_reply_chars", 600)),
        ambient_channels=channels,
        model_provider=str(discord_ext.get("model_provider", "meta")),
        model_name=str(
            discord_ext.get("model_name", "muse-spark-1.3-contributor")
        ),
        source="chimera-0.6.0",
        chimera_id=str(manifest.get("cartridge_id", "")),
    )


def _load_flat(data: dict, path: Path) -> Persona:
    """Load a flat Discord JSON cartridge (the live bots' shape)."""
    required = (
        "name", "command", "description", "system_prompt",
        "ambient_system_prompt", "ambient_reply_prompt",
        "ambient_opener_prompt", "deflect_long_message", "help_text",
    )
    missing = [key for key in required if not data.get(key)]
    if missing:
        raise ValueError(
            f"cartridge {path} is missing: {', '.join(missing)}"
        )
    channels = tuple(
        name.strip().lower()
        for name in data.get("ambient_channels", ["volvabard", "general"])
        if str(name).strip()
    ) or ("volvabard", "general")
    return Persona(
        name=str(data["name"]),
        command=str(data["command"]),
        description=str(data["description"]),
        system_prompt=str(data["system_prompt"]),
        ambient_system_prompt=str(data["ambient_system_prompt"]),
        ambient_reply_prompt=str(data["ambient_reply_prompt"]),
        ambient_opener_prompt=str(data["ambient_opener_prompt"]),
        deflect_long_message=str(data["deflect_long_message"]),
        help_text=str(data["help_text"]),
        max_reply_chars=int(data.get("max_reply_chars", 600)),
        ambient_channels=channels,
        model_provider=str(data.get("model_provider", "meta")),
        model_name=str(
            data.get("model_name", "muse-spark-1.3-contributor")
        ),
        source="flat-discord",
        register_prompts=_register_prompts(data, path),
    )


def _register_prompts(data: dict, path: Path) -> tuple[tuple[str, str], ...]:
    """Optional "register_prompts": {"book": "...", "movie": "..."}."""
    raw = data.get("register_prompts") or {}
    if not isinstance(raw, dict):
        raise ValueError(f"cartridge {path}: register_prompts must be an object")
    pairs = []
    for name, prompt in raw.items():
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError(
                f"cartridge {path}: register_prompts.{name} must be non-empty text"
            )
        pairs.append((str(name), prompt))
    return tuple(pairs)


def load_cartridge(path: Path) -> Persona:
    """Load a persona cartridge from a JSON file. No code runs from it.

    Accepts the flat Discord JSON and CHIMERA 0.6.0. Raises
    FileNotFoundError / ValueError with a plain message if the
    cartridge is missing or incomplete — a bad cartridge must fail
    at startup, never silently run as a different persona.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    manifest = data.get("manifest", {})
    if (
        manifest.get("schema_name") == CHIMERA_SCHEMA_NAME
        or manifest.get("schema_version") == CHIMERA_SCHEMA_VERSION
        or ("identity" in data and "communication" in data)
    ):
        return _load_chimera(data, Path(path))
    return _load_flat(data, Path(path))
