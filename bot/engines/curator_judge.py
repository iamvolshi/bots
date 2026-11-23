"""The Curator's judge: CLM-8B, a System One decision model, in tiers.

CLM-8B (Stanford and NVIDIA, Apache-2.0, open weights) never writes text.
It scores the options it is given, one answer per question, in one pass
per request. Jev and Jebadiah are not used: that direction was cancelled
Nov 23 (.kiro/steering/tech.md). The Curator hands it what the
counting could not settle (which inferred words are cases) with the user's
turns as the state, and asks in three tiers, each narrowing the one before:

1. a percentage on each choice (choice over every candidate, plus "none"),
   with a score on how lasting the interest is, in the same pass;
2. of those that stand, which is best, or the top two (choice);
3. for each survivor, yes or no: does this mean this (noul).

CLM-8B is served by `clm-serve` (github.com/Contrastive-LM/CLM) behind the
System One wire format: POST <CLM_BASE_URL>/v1/systemone, with noul, choice
and score questions. CLM_BASE_URL names the server (no default: the
Curator runs unjudged without one); CLM_API_KEY, when set, is sent as a
Bearer key. Keys live in env vars only.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable

CLM_MODEL = "clm-latest"
SYSTEMONE_PATH = "/v1/systemone"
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


class JudgeError(Exception):
    """The judge answered with something that is not a System One reply."""


def _case_question(candidates: list[str]) -> dict:
    criteria = {c: f"The user keeps coming back to '{c}': a person, project, design, decision, "
                   f"dispute or open question of theirs" for c in candidates}
    criteria[NONE] = "None of these: passing words, no lasting subject"
    return {"type": "choice", "instructions": "Which of these is a subject the user cares about?",
            "criteria": criteria}


class SystemOneJudge:
    """Three tiers over one System One endpoint. Answers are cached per ask."""

    name = "CLM-8B"

    def __init__(self, base_url: str, api_key: str | None = None, model: str = CLM_MODEL,
                 transport: Transport | None = None) -> None:
        base = base_url.rstrip("/")
        self.url = base if base.endswith(SYSTEMONE_PATH) else base + SYSTEMONE_PATH
        self.api_key, self.model = api_key, model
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
            raise JudgeError("the reply carries no answer for every question")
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


def judge_from_env(environ: dict | None = None) -> SystemOneJudge | None:
    """CLM-8B when CLM_BASE_URL is set (CLM_API_KEY optional); else None."""
    env = os.environ if environ is None else environ
    url = env.get("CLM_BASE_URL", "").strip()
    if not url:
        return None
    key = env.get("CLM_API_KEY", "").strip()
    return SystemOneJudge(base_url=url, api_key=key or None, model=env.get("CLM_MODEL", "").strip() or CLM_MODEL)
