"""The Curator's judge: Jev (TypeSafe AI's System One model), in tiers.

Jev never writes text. It scores the options it is given, one answer per
question, in one parallel pass per request. The Curator hands it what the
counting could not settle (which inferred words are cases) with the user's
turns as the state, and asks in three tiers, each narrowing the one before:

1. a percentage on each choice (choice over every candidate, plus "none"),
   with a score on how lasting the interest is, in the same pass;
2. of those that stand, which is best, or the top two (choice);
3. for each survivor, yes or no: does this mean this (noul).

Endpoint POST https://api.typesafe.ai/v1/systemone, key in TYPESAFE_API_KEY.
JEV_URL points it elsewhere: Jebadiah (open weights, Apache-2.0) serves the
same /v1/systemone locally, with no key.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable

JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_MODEL = "jev-latest"
# Tier 1: a candidate stands at this share or more, at most TOP of them.
TIER1_FLOOR = 0.10
TOP = 4
# Tier 2: the runner-up stays when it is at least this share of the best.
TIER2_RUNNER_UP = 0.5
# Tier 3: yes at this probability or more.
TIER3_YES = 0.5
NONE = "none"

Transport = Callable[[str, dict, dict], dict]  # (url, headers, body) -> reply


def _http(url: str, headers: dict, body: dict, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https/local URL)
        return json.loads(resp.read().decode())


class JevError(Exception):
    """Jev answered with something that is not a System One reply."""


def _case_question(candidates: list[str]) -> dict:
    criteria = {c: f"The user keeps coming back to '{c}': a person, project, design, decision, "
                   f"dispute or open question of theirs" for c in candidates}
    criteria[NONE] = "None of these: passing words, no lasting subject"
    return {"type": "choice", "instructions": "Which of these is a subject the user cares about?",
            "criteria": criteria}


class JevJudge:
    """Three tiers over one System One endpoint. Answers are cached per ask."""

    name = "Jev"

    def __init__(self, url: str = JEV_URL, api_key: str | None = None, model: str = JEV_MODEL,
                 transport: Transport | None = None) -> None:
        self.url, self.api_key, self.model = url, api_key, model
        self.transport = transport or _http
        self._cache: dict[tuple[str, tuple[str, ...]], list[str]] = {}
        self.tiers: list[dict] = []  # the last judgment's tier answers, for the report

    def ask(self, state: str, questions: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        reply = self.transport(self.url, headers, {"model": self.model, "state": state, "questions": questions})
        answers = reply.get("answers") if isinstance(reply, dict) else None
        if not isinstance(answers, dict) or set(answers) != set(questions):
            raise JevError("the reply carries no answer for every question")
        return answers

    def judge(self, state: str, candidates: list[str]) -> list[str]:
        key = (state, tuple(candidates))
        if key not in self._cache:
            self._cache[key] = self._tiers(state, list(candidates))
        return self._cache[key]

    def _tiers(self, state: str, candidates: list[str]) -> list[str]:
        self.tiers = []
        # Tier 1: a percentage on each choice, and how lasting, in one pass.
        a1 = self.ask(state, {
            "cases": _case_question(candidates),
            "lasting": {"type": "score", "instructions": "How lasting is the user's interest across these turns?",
                        "criteria": ["One-off remarks", "Comes up now and then", "Keeps coming back"]},
        })
        probs = {c: float(a1["cases"].get("probabilities", {}).get(c, 0.0)) for c in candidates}
        self.tiers.append({"tier": 1, "probabilities": probs, "lasting": a1["lasting"].get("score")})
        standing = sorted((c for c in candidates if probs[c] >= TIER1_FLOOR), key=lambda c: (-probs[c], c))[:TOP]
        if not standing:
            return []
        # Tier 2: of those, the best, or the top two.
        if len(standing) > 1:
            a2 = self.ask(state, {"best": _case_question(standing)})
            p2 = {c: float(a2["best"].get("probabilities", {}).get(c, 0.0)) for c in standing}
            ranked = sorted(standing, key=lambda c: (-p2[c], c))
            best = ranked[0]
            standing = [best] + ([ranked[1]] if p2[ranked[1]] >= TIER2_RUNNER_UP * p2[best] > 0 else [])
            self.tiers.append({"tier": 2, "probabilities": p2, "kept": standing})
        # Tier 3: yes or no, does this mean this.
        a3 = self.ask(state, {
            f"is_{i}": {"type": "noul",
                        "instructions": f"Is '{c}' a subject the user keeps coming back to, not a passing remark?"}
            for i, c in enumerate(standing)
        })
        yes = {c: float(a3[f"is_{i}"].get("noul", 0.0)) for i, c in enumerate(standing)}
        self.tiers.append({"tier": 3, "yes": yes})
        return [c for c in standing if yes[c] >= TIER3_YES]


def judge_from_env(environ: dict | None = None) -> JevJudge | None:
    """Jev when TYPESAFE_API_KEY is set; Jebadiah (or any) when JEV_URL is; else None."""
    env = os.environ if environ is None else environ
    key = env.get("TYPESAFE_API_KEY", "").strip()
    url = env.get("JEV_URL", "").strip()
    if url:
        return JevJudge(url=url, api_key=key or None)
    if key:
        return JevJudge(api_key=key)
    return None
