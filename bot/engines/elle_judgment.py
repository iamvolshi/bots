"""ELLE's judgment socket, wired: one model call judges each new lesson
candidate before it becomes a lesson.

The contract is the real ELLE's (volshi-ai/ELLE @ 4857df8,
src/elle/learning/judgment_strategy.py): the vocabulary line below is
byte-identical to JudgmentStrategy.judgment_vocabulary(), and the ladder
in `verdict_of` is JudgmentStrategy.judge(): the reply is stripped and
uppercased, then substring-matched, REJECTED first (a reply quoting both
keywords is a discard), then CONCLUDED; anything else stays GRAY.

This module does three things and nothing else:
1. builds the judgment request: the candidate's text and its rule, nothing
   more (no history, no engine context, no cartridge voice);
2. calls the model through the one sync bridge (model.sync_reply_fn) on
   the ELLE route (config.elle_route), with a larger token cap, since a
   reasoning model's reasoning bills inside it;
3. maps the reply through the ladder to CONCLUDED, REJECTED or GRAY.

A failed call (ModelError, a timeout, an empty reply) raises
JudgmentFailed: ELLE leaves that candidate unjudged and judges it again
on the next turn.
"""
from __future__ import annotations

import logging
from typing import Callable

from ..config import Route, elle_route

# Verbatim from real ELLE's JudgmentStrategy.judgment_vocabulary().
VOCABULARY = (
    "CONCLUDED (form definitive rule), REJECTED (thesis dismissed), "
    "or GRAY (remain under developmental observation)."
)

SYSTEM_PROMPT = (
    "You judge whether a lesson derived about a user is sound. "
    "Reply with exactly one verdict word."
)

# The verdict is a few tokens; this is room for the reasoning before it.
JUDGMENT_MAX_TOKENS = 2000
# A judgment that takes longer gives no verdict (the candidate is judged
# again next turn). Short, because the Discord bot waits on it inside its
# event loop: a long wait there stalls the gateway heartbeat.
JUDGMENT_TIMEOUT_S = 20.0

CONCLUDED = "CONCLUDED"
REJECTED = "REJECTED"
GRAY = "GRAY"

# (candidate text, rule) -> CONCLUDED | REJECTED | GRAY; raises JudgmentFailed.
Judge = Callable[[str, str], str]
# The bridge's shape: (route, user_text, history, system_prompt, engine_context) -> reply.
ReplyFn = Callable[[Route, str, list, str, str], str]


class JudgmentFailed(Exception):
    """The judgment call gave no verdict (model error, timeout, empty reply)."""


def judgment_text(text: str, rule: str) -> str:
    """The user message of the judgment call."""
    return f"Candidate lesson: {text}\nDerived by rule: {rule}\nVerdict: {VOCABULARY}"


def verdict_of(reply: str) -> str:
    """Real ELLE's ladder: REJECTED is checked first, then CONCLUDED; else GRAY."""
    raw = reply.strip().upper()
    if REJECTED in raw:
        return REJECTED
    if CONCLUDED in raw:
        return CONCLUDED
    return GRAY


def make_judge(route: Route, reply_fn: ReplyFn | None = None) -> Judge:
    """A judge on `route`. `reply_fn` defaults to the one sync bridge
    with the judgment token cap; tests pass a stub (never a live model)."""
    if reply_fn is None:
        from ..model import sync_reply_fn

        reply_fn = sync_reply_fn(max_tokens=JUDGMENT_MAX_TOKENS, timeout_s=JUDGMENT_TIMEOUT_S)

    def judge(text: str, rule: str) -> str:
        try:
            reply = reply_fn(route, judgment_text(text, rule), [], SYSTEM_PROMPT, "")
        except Exception as exc:  # ModelError, timeout, a bridge failure
            raise JudgmentFailed(str(exc)) from exc
        if not isinstance(reply, str) or not reply.strip():
            raise JudgmentFailed("the judgment call returned an empty reply")
        return verdict_of(reply)

    return judge


# The one warning both boots give when the ELLE route is unset.
RULES_ONLY_WARNING = "ELLE_PROVIDER not set: ELLE runs rules-only (no judgment call)"


def judge_from_env(logger: logging.Logger | None = None) -> Judge | None:
    """The judge on the configured ELLE route, or None (rules-only ELLE:
    the caller warns with RULES_ONLY_WARNING). A set but bad route raises
    ConfigError: never judge on a guessed route."""
    route = elle_route()
    if route is None:
        return None
    (logger or logging.getLogger("elle")).info(
        "ELLE judgment route: provider=%s model=%s", route.provider, route.model,
    )
    return make_judge(route)
