"""Model client for the VOLSHi bots. One interface, five providers.

Added 2026-11-18 (for ARCHETRON, Nemotron 3.5 Bolt E4B): `nvidia` (NVIDIA build.nvidia.com,
OpenAI-compatible, https://integrate.api.nvidia.com/v1/chat/completions,
Bearer NVIDIA_API_KEY; model id from NVIDIA_MODEL, never guessed). No
`reasoning_effort`; max_tokens 4000, as for the other reasoning models.

Added 2026-11-17 for the Book/Movie switch: `subq` (SubQ,
OpenAI-compatible, https://api.subq.ai/v1/chat/completions, Bearer
SUBQ_API_KEY) and `mercury` (Inception Labs Mercury, OpenAI-compatible,
https://api.inceptionlabs.ai/v1/chat/completions, Bearer
INCEPTION_API_KEY; shape from volshi-ai/trifecta
service/mercury_client.py). Neither gets Meta's `reasoning_effort`.
Routes (provider + model + key + endpoint) are resolved in
config.route_for; an unknown provider is refused.

Default provider is Meta (verified, 2026-11-05, official docs):
- Base URL https://api.meta.ai/v1, Chat Completions POST
  /chat/completions, OpenAI-compatible — dev.meta.ai/docs/protocols/chat-completions
  and dev.meta.ai/docs/quickstart.
- Auth: Bearer MODEL_API_KEY, key format LLM|{id}|{secret}.
- Models: muse-spark-1.3 ($1.25/$4.25 per 1M) and
  muse-spark-1.3-contributor ($0.10/$0.20 — Meta may train on the
  prompts/completions; Darren, Nov 5: contributor is fine for
  Discord chat). Default here is the contributor.
- Spark is a reasoning model: reasoning_effort "none" is NOT
  supported (HTTP 400), so we send "minimal" to keep replies fast
  and cheap; reasoning tokens bill at the output rate.
- Darren's $150 hackathon credit: Meta's waiver said $150 in Model
  API credits for development over a ten (10) day period (Oct 26–
  Nov 4 hackathon) — check dev.meta.ai/usage whether it is still
  live; spending beyond credits is charged to the card on file.

Fallback provider is OpenRouter, via
POST https://openrouter.ai/api/v1/chat/completions, OpenAI-compatible.
Glimmer was Judge 3 in the Curator demo; it is a reasoning model
and can return content=None with the answer in `reasoning` — the
content || reasoning fallback below covers that.

The model is the voice, not the machine. The engines (see
bot/engines/) run before every model call and hand it an engine
context block; the model never sees a message without one.
"""
from __future__ import annotations

import aiohttp

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
META_URL = "https://api.meta.ai/v1/chat/completions"
SUBQ_URL = "https://api.subq.ai/v1/chat/completions"
MERCURY_URL = "https://api.inceptionlabs.ai/v1/chat/completions"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
DEFAULT_MAX_TOKENS = 300


class ModelError(Exception):
    """A model call failed, or the provider is not configured."""


async def generate_reply(
    *,
    provider: str,
    model: str,
    api_key: str,
    meta_url: str,
    user_text: str,
    history: list[dict[str, str]] | None = None,
    system_prompt: str | None = None,
    engine_context: str | None = None,
    timeout_s: float = 60.0,
    max_tokens: int | None = None,
) -> str:
    """Return one short reply, or raise ModelError.

    `system_prompt` is the loaded cartridge's voice. `engine_context`
    is the ARCHE engine pass for this message (TEMPE stamp, KATIE
    registration, ERIE result, ELLE lessons) — sent as a second
    system message, so the model always answers inside the loop.
    `history` is the recent conversation in this channel, so the
    reply can follow a thread instead of answering each message as
    if it were the first. The user text is the Discord message only
    — no other user data is sent to the model.
    """
    # `max_tokens`: None keeps the per-provider default below. A reasoning
    # model's reasoning bills inside the cap, so a call that must reason
    # before a short answer (ELLE's judgment) passes a larger one.
    if provider == "openrouter":
        url = OPENROUTER_URL
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://volshi.com",
            "X-Title": "VOLSHi Discord Bot",
        }
    elif provider == "meta":
        url = meta_url or META_URL
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
    elif provider == "subq":
        # SubQ: OpenAI-compatible Chat Completions, Bearer SUBQ_API_KEY.
        # `meta_url` carries the route's endpoint (config.route_for).
        url = meta_url or SUBQ_URL
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
    elif provider == "mercury":
        # Mercury (Inception Labs): OpenAI-compatible, Bearer
        # INCEPTION_API_KEY. Endpoint shape from volshi-ai/trifecta
        # service/mercury_client.py.
        url = meta_url or MERCURY_URL
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
    elif provider == "nvidia":
        # NVIDIA (build.nvidia.com): OpenAI-compatible, Bearer
        # NVIDIA_API_KEY. No provider-specific params.
        url = meta_url or NVIDIA_URL
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
    else:
        raise ModelError(f"unknown MODEL_PROVIDER {provider!r}")

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    if engine_context:
        messages.append({"role": "system", "content": engine_context})
    # History turns carry day/tick provenance keys in addition to
    # role/content; strip those before sending to the model. A turn's
    # voice rides as the message's `name`, not in its content: a
    # [register] prefix in the content gets echoed back as part of the
    # reply (the model copies the tag with the words), while `name`
    # says who spoke without becoming words to repeat. Turns with no
    # voice (user turns, unregistered replies) carry no name.
    clean_history = []
    for turn in (history or []):
        if "role" not in turn or "content" not in turn:
            continue
        msg: dict[str, str] = {"role": turn["role"], "content": turn["content"]}
        if turn.get("register"):
            msg["name"] = f"Frankenstein-{turn['register']}"
        clean_history.append(msg)
    messages.extend(clean_history)
    messages.append({"role": "user", "content": user_text})

    payload: dict = {
        "model": model,
        "messages": messages,
        # Spark and Mercury 3 are reasoning models: reasoning tokens
        # bill inside max_tokens (Mercury spent 150-420 of them on one
        # short Book reply, 2026-11-17), so a 300 cap can leave an empty
        # answer. They get the larger budget, and so does NVIDIA's
        # reasoning-capable Nemotron (added 2026-11-18).
        "max_tokens": max_tokens if max_tokens is not None else (
            4000 if provider in ("meta", "mercury", "nvidia") else DEFAULT_MAX_TOKENS
        ),
        # SubQ Savant accepts only temperature 1: 0.7 got a live HTTP 400
        # "'temperature' must be 1." (Elara, Render, 2026-11-18).
        "temperature": 1 if provider == "subq" else 0.7,
    }
    if provider == "meta":
        # Spark is a reasoning model: "minimal" keeps a short Discord
        # reply from burning a full reasoning budget. "none" is not
        # supported by Spark (HTTP 400), so never send it.
        payload["reasoning_effort"] = "minimal"
    try:
        timeout = aiohttp.ClientTimeout(total=timeout_s)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload, headers=headers) as resp:
                if resp.status != 200:
                    body = (await resp.text())[:300]
                    raise ModelError(
                        f"model API returned HTTP {resp.status}: {body}"
                    )
                data = await resp.json()
    except ModelError:
        raise
    except Exception as exc:  # network / timeout / bad JSON
        raise ModelError(f"model call failed: {exc}") from exc

    try:
        msg = data["choices"][0]["message"]
        # Reasoning models can return content=None and put the answer
        # in `reasoning` (Glimmer did this live, 2026-11-05; Curator
        # used the same content || reasoning fallback).
        # Take content first, reasoning as fallback, never .strip()
        # a None.
        raw = msg.get("content") or msg.get("reasoning") or msg.get("reasoning_content")
        text = raw.strip() if isinstance(raw, str) else ""
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ModelError(f"unexpected model response shape: {exc}") from exc
    if not text:
        raise ModelError("model returned an empty reply")
    return text


def sync_reply_fn(max_tokens: int | None = None, timeout_s: float | None = None):
    """The one sync bridge to `generate_reply`: a function
    (route, user_text, history, system_prompt, engine_context) -> reply
    that runs the async call to completion. The connector's reply call
    and ELLE's judgment call both go through it.

    With no event loop running in this thread (the connector's HTTP
    handler threads) it is `asyncio.run`. Called from inside a running
    loop (the Discord bot records replies from its event loop), a second
    `asyncio.run` there is refused, so the call runs to completion on a
    worker thread with its own loop instead. That worker blocks the caller
    until it answers, bounded by `timeout_s` (None: generate_reply's own
    default).
    """
    import asyncio
    import concurrent.futures

    def reply(route, user_text: str, history: list, system_prompt: str, engine_context: str) -> str:
        def run() -> str:
            return asyncio.run(
                generate_reply(
                    provider=route.provider, model=route.model,
                    api_key=route.api_key, meta_url=route.url,
                    user_text=user_text, history=history,
                    system_prompt=system_prompt, engine_context=engine_context,
                    max_tokens=max_tokens,
                    **({} if timeout_s is None else {"timeout_s": timeout_s}),
                )
            )

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return run()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(run).result()

    return reply
