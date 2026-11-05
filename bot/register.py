"""Register render — the Mansplainer two-step, for Caveman.

The pattern is verified in the trifecta
(~/workspace/trifecta-repo/service/mansplainer.py): the record's
answer is composed in plain register first, then rendered through
MIT_TO_CAVEMAN on its way to the visitor. The prompts below are
Mansplainer's own, carried verbatim from that module (which
carried them verbatim from ArchePersona/Mansplainer's
REGISTER_PROMPTS). The render is a second model call on every
Caveman turn, at temperature 0.35 — the app translates at 0.35,
the engine keeps its temperature.

The render is a render only: constraint 2 of the prompt is
"Never drop the essential truth or consequence of the message."
It changes voice, never facts. If the render comes back empty,
that is a ModelError — the caller decides how to degrade (the
bot falls back to the plain answer rather than going silent).
"""
from __future__ import annotations

from .model import ModelError, generate_reply

REGISTER_PROMPTS = {
    "MIT_TO_CAVEMAN": {
        "name": "MIT → Caveman",
        "system": """You are Mansplainer's Dual-Register Linguistic Engine. 
Your task: Reduce complex corporate jargon, academic prose, high-level theory, and technical fluff into crude, simple, punchy, blunt, primitive caveman statements.
    
CRITICAL CONSTRAINTS:
1. Strip all jargon and buzzwords. Use short, guttural, direct words (e.g. "me", "make", "fire", "rock", "fast", "no work", "big broken").
2. Never drop the essential truth or consequence of the message.
3. Output ONLY the translated caveman text. Do not provide quotes, introductory conversational filler, or commentary.""",
        "wrap": "Translate this academic/corporate text into direct caveman register:\n\"\"\"\n{text}\n\"\"\"",
    },
}

# The app translates at 0.35; the engine keeps its temperature.
RENDER_TEMPERATURE = 0.35
RENDER_MAX_TOKENS = 1024


async def render_register(
    *,
    text: str,
    mode: str,
    provider: str,
    model: str,
    api_key: str,
    meta_url: str,
    temperature: float = RENDER_TEMPERATURE,
    max_tokens: int = RENDER_MAX_TOKENS,
) -> str:
    """Render plain text through a Mansplainer register.

    Raises ModelError on an unknown mode, a transport failure,
    or an empty render — callers decide how to degrade.
    """
    cfg = REGISTER_PROMPTS.get(mode)
    if cfg is None:
        raise ModelError(f"unknown register render mode {mode!r}")
    out = await generate_reply(
        provider=provider,
        model=model,
        api_key=api_key,
        meta_url=meta_url,
        user_text=cfg["wrap"].format(text=text),
        system_prompt=cfg["system"],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    out = (out or "").strip()
    if not out:
        raise ModelError("register render came back empty")
    return out
