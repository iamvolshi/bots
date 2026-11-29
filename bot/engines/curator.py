"""Curator: the tool that files the user's subjects into folders.

Not an engine: no voice, no persona, no chat presence. It watches the
interaction, finds the subjects the user is curious about, and files one
folder per subject through KATIE's append path (register_folder), so each
folder is born with its own KID. That is the whole job.

Finding a subject is the transcript case crawler method
(skills/transcript-case-crawler/SKILL.md, built in curator_cases): the
user's own turns, newest first; a subject named by the user is EXPLICIT,
one inferred from the flow is GREY; shade is counted. The scope (Darren,
Nov 23) is the user's life only: a book, a chapter, a letter or any
ingested source never becomes a folder on its own. Where counting cannot
settle a case, the judge (curator_judge: the NIM_MODEL chat model, in tiers) decides.

Append-only (Darren, Nov 22): a folder is never edited. When a case
materially changes (is_material), filing writes a NEW folder entry whose `supersedes` names the
folder it replaces; the old one stays.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .curator_cases import Case, Judge, case_file, find_cases, shade_band
from .katie import FOLDER_PREFIX, KatieKernel, KatieRecord
from .tempe import TempeSocket


@dataclass(frozen=True)
class Filed:
    """One folder as filing left it."""

    subject: str
    kid: int | None
    event_id: str
    action: str  # "filed" (new), "refiled" (its case file changed), "skipped" (unchanged)
    status: str = ""  # EXPLICIT, GREY or fact
    shade: int = 0


def folder_subject(subject: str) -> str:
    return f"{FOLDER_PREFIX}{subject}"


def subjects(katie: KatieKernel, judge: Judge | None = None) -> list[Case]:
    """The user's subjects, by the case crawler method."""
    return find_cases(katie, judge)


def latest_folders(katie: KatieKernel) -> dict[str, KatieRecord]:
    """Subject -> its newest folder entry (the one nothing supersedes)."""
    out: dict[str, KatieRecord] = {}
    for e in katie.entries():
        if e.subject.startswith(FOLDER_PREFIX):
            out[e.subject[len(FOLDER_PREFIX):]] = e
    return out


_STATUS = re.compile(r"^- Status: (\S+)", re.M)
_SHADE = re.compile(r"^- Shade: (\d+) of", re.M)
_ASKED = re.compile(r"^- [^:\n]+: question asked ", re.M)


def is_material(prior_content: str, case: Case) -> bool:
    """Does the case differ from its filed folder in a way worth a new entry?

    Material, and only this: a new question instance, a shade-band change
    (bands 1-3, 4-7, 8-9), or a status change. A mention or an opinion that
    stays inside its band is not. shortcut: the filed folder is read back
    from its text, so a folder in an older layout reads as material once."""
    status, shade = _STATUS.search(prior_content), _SHADE.search(prior_content)
    if not status or not shade:
        return True
    asked = sum(i.kind == "question" for i in case.instances)
    return (status.group(1) != case.status
            or shade_band(int(shade.group(1))) != shade_band(case.shade)
            or asked > len(_ASKED.findall(prior_content)))


def file_record(katie: KatieKernel, tempe: TempeSocket, judge: Judge | None = None) -> list[Filed]:
    """File every case. Idempotent: an unchanged or immaterially changed folder is skipped."""
    return file_cases(katie, tempe, subjects(katie, judge))


def file_cases(katie: KatieKernel, tempe: TempeSocket, cases: list[Case]) -> list[Filed]:
    """Write found cases as folders. Fast: no judge call happens here."""
    existing = latest_folders(katie)
    report: list[Filed] = []
    for case in cases:
        index = case_file(case)
        prior = existing.get(case.subject)
        if prior is not None and (prior.content == index or not is_material(prior.content, case)):
            report.append(Filed(case.subject, katie.kid_number(prior.kid), prior.event_id, "skipped",
                                case.status, case.shade))
            continue
        folder = katie.register_folder(
            stamp=tempe.stamp(),
            subject=case.subject,
            content=index,
            reason=(f"Curator filed folder for {case.subject}" if prior is None
                    else f"Curator re-filed folder for {case.subject}: its case file changed"),
            supersedes=prior.event_id if prior is not None else None,
        )
        report.append(Filed(case.subject, katie.kid_number(folder.kid), folder.event_id,
                            "filed" if prior is None else "refiled", case.status, case.shade))
    return report


def catalog_pool(katie: KatieKernel) -> list[dict]:
    """ERIE's pool for the Curator page: the newest folder entry of each subject."""
    return [
        {
            "content": f.content,
            "day": f.day,
            "tick": f.tick,
            "kid": f.kid,
            "event_id": f.event_id,
            "author_name": "Curator",
        }
        for f in latest_folders(katie).values()
    ]
