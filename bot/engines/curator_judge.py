"""The Curator's judge: Nemotron 3 Ultra, in tiers, over chat completions.

Darren, Nov 23: a strong reasoning model judges what the Curator's counting
could not settle (which inferred words are cases). The pick is NVIDIA's
Nemotron 3 Ultra (`nvidia/nemotron-3-ultra-550b-a55b`) on NVIDIA's free
tier, OpenAI-compatible: POST <NIM_BASE_URL>/chat/completions. The System
One direction (Jev, Jebadiah, CLM-8B) is closed.

The user's turns are the state. Three tiers, each narrowing the one before:

1. choice + score: a percentage on each candidate (plus "none"), and a
   score for how lasting the interest is, in one call;
2. choice: of those that stand, which is best, or the top two;
3. noul: for each survivor, yes or no, does this mean this.

The model answers each tier with one JSON object, parsed strictly: a reply
that is not that object is a failed tier, never a guess. A failed tier
raises TierFailed carrying the previous tier's standing, so the Curator
keeps those candidates, marked "not judged".

NIM_API_KEY (env only) turns the judge on; NIM_BASE_URL overrides the URL.
With no key the judge is off and inferred subjects stay GREY, not judged.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Callable

NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
NIM_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
CHAT_PATH = "/chat/completions"
# Tier 1: a candidate stands at this share or more, at most TOP of them.
TIER1_FLOOR = 0.10
TOP = 4
# Tier 2: the runner-up stays when it is at least this share of the best.
TIER2_RUNNER_UP = 0.5
# Tier 3: yes at this probability or more.
TIER3_YES = 0.5
NONE = "none"
LASTING = ["One-off remarks", "Comes up now and then", "Keeps coming back"]

Transport = Callable[[str, dict, dict], dict]  # (url, headers, body) -> reply


def _http(url: str, headers: dict, body: dict, timeout: float = 60.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https URL)
        return json.loads(resp.read().decode())


class JudgeError(Exception):
    """The judge's reply is not the JSON object the tier asked for."""


class TierFailed(Exception):
    """A tier failed; `standing` is the previous tier's standing (None: no tier stood)."""

    def __init__(self, tier: int, reason: str, standing: list[str] | None) -> None:
        super().__init__(f"tier {tier} failed: {reason}")
        self.tier, self.reason, self.standing = tier, reason, standing


SYSTEM = (
    "You are the Curator's judge. The Curator files the subjects a user keeps "
    "coming back to: a person, project, design, decision, dispute or open "
    "question of theirs, not a passing remark. You read the user's turns and "
    "answer the one question asked with ONE JSON object, exactly the shape "
    "given, and nothing else: no prose, no code fence."
)


def _fence(text: str) -> str:
    """Drop a <think> block and one ```json fence, if the model added them."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    m = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.S)
    return m.group(1) if m else text


def _prob(v: object) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= float(v) <= 1.0:
        raise JudgeError(f"not a probability between 0 and 1: {v!r}")
    return float(v)


def _probs(obj: dict, key: str, names: list[str]) -> dict[str, float]:
    got = obj.get(key)
    if not isinstance(got, dict) or set(got) != set(names):
        raise JudgeError(f"'{key}' must hold exactly {names}")
    return {n: _prob(got[n]) for n in names}


class ChatJudge:
    """Three tiers over one chat-completions endpoint. Judgments are cached per ask."""

    name = "Nemotron 3 Ultra"

    def __init__(self, api_key: str, base_url: str = NIM_BASE_URL, model: str = NIM_MODEL,
                 transport: Transport | None = None) -> None:
        base = base_url.rstrip("/")
        self.url = base if base.endswith(CHAT_PATH) else base + CHAT_PATH
        self.api_key, self.model = api_key, model
        self.transport = transport or _http
        self._cache: dict[tuple[str, tuple[str, ...]], list[str]] = {}
        self.tiers: list[dict] = []  # the last judgment's tier answers, for the report

    def ask(self, state: str, question: str, shape: str) -> dict:
        """One tier: the turns and the question in, one JSON object out."""
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 1024,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"The user's turns, oldest first:\n{state}\n\n"
                                            f"Question: {question}\nAnswer with this JSON shape: {shape}"},
            ],
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"}
        reply = self.transport(self.url, headers, body)
        try:
            text = reply["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise JudgeError("the reply carries no message content") from None
        if not isinstance(text, str):
            raise JudgeError("the message content is not text")
        try:
            obj = json.loads(_fence(text))
        except ValueError:
            raise JudgeError("the message is not one JSON object") from None
        if not isinstance(obj, dict):
            raise JudgeError("the message is not one JSON object")
        return obj

    def judge(self, state: str, candidates: list[str]) -> list[str]:
        key = (state, tuple(candidates))
        if key not in self._cache:
            self._cache[key] = self._tiers(state, list(candidates))
        return self._cache[key]

    def _tier(self, n: int, standing: list[str] | None, fn: Callable[[], object]):
        try:
            return fn()
        except Exception as exc:  # a failed tier is not a guess
            raise TierFailed(n, f"{type(exc).__name__}: {exc}", standing) from exc

    def _tiers(self, state: str, candidates: list[str]) -> list[str]:
        self.tiers = []
        names = candidates + [NONE]
        listing = ", ".join(json.dumps(c) for c in candidates)

        # Tier 1, choice + score: a percentage on each candidate, and how lasting.
        def tier1():
            obj = self.ask(state, f"Which of these is a subject the user cares about: {listing}, or "
                                  f"{NONE!r} for none of them? Give each a probability; they sum to 1. "
                                  f"Then score how lasting the interest is: 0 = {LASTING[0]}, "
                                  f"1 = {LASTING[1]}, 2 = {LASTING[2]}.",
                           '{"probabilities": {"<candidate>": 0.0, "none": 0.0}, "lasting": 0.0}')
            probs = _probs(obj, "probabilities", names)
            lasting = obj.get("lasting")
            if isinstance(lasting, bool) or not isinstance(lasting, (int, float)) or not 0 <= lasting <= 2:
                raise JudgeError(f"'lasting' must be a score from 0 to 2: {lasting!r}")
            return probs, float(lasting)

        probs, lasting = self._tier(1, None, tier1)
        self.tiers.append({"tier": 1, "probabilities": probs, "lasting": lasting})
        standing = sorted((c for c in candidates if probs[c] >= TIER1_FLOOR), key=lambda c: (-probs[c], c))[:TOP]
        if not standing:
            return []

        # Tier 2, choice: of those, the best, or the top two.
        if len(standing) > 1:
            names2 = standing + [NONE]
            shown = ", ".join(json.dumps(c) for c in standing)

            def tier2():
                obj = self.ask(state, f"Of these, which is the best subject for this user: {shown}, "
                                      f"or {NONE!r}? Give each a probability; they sum to 1.",
                               '{"probabilities": {"<candidate>": 0.0, "none": 0.0}}')
                return _probs(obj, "probabilities", names2)

            p2 = self._tier(2, list(standing), tier2)
            ranked = sorted(standing, key=lambda c: (-p2[c], c))
            best = ranked[0]
            standing = [best] + ([ranked[1]] if p2[ranked[1]] >= TIER2_RUNNER_UP * p2[best] > 0 else [])
            self.tiers.append({"tier": 2, "probabilities": p2, "kept": standing})

        # Tier 3, noul: yes or no, does this mean this, per survivor.
        survivors = list(standing)
        shown = ", ".join(json.dumps(c) for c in survivors)

        def tier3():
            obj = self.ask(state, f"For each of {shown}: is it a subject the user keeps coming back to, "
                                  f"not a passing remark? Give the probability of yes for each.",
                           '{"yes": {"<candidate>": 0.0}}')
            return _probs(obj, "yes", survivors)

        yes = self._tier(3, survivors, tier3)
        self.tiers.append({"tier": 3, "yes": yes})
        return [c for c in survivors if yes[c] >= TIER3_YES]


def judge_from_env(environ: dict | None = None) -> ChatJudge | None:
    """Nemotron 3 Ultra when NIM_API_KEY is set (NIM_BASE_URL optional); else None."""
    env = os.environ if environ is None else environ
    key = env.get("NIM_API_KEY", "").strip()
    if not key:
        return None
    return ChatJudge(api_key=key, base_url=env.get("NIM_BASE_URL", "").strip() or NIM_BASE_URL)
