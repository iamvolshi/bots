"""Curator: the tool that files the record into subject folders.

Not an engine: no voice, no persona, no model call, no chat presence.
It reads the record, finds the subjects already on its entries, and files
one folder per subject through KATIE's append path (register_folder), so
each folder is born with its own KID. The folders are Curator's report of
what it did: they sit in the record, where ERIE can read them.

Append-only (Darren, Nov 22): a folder is never edited. When a subject's
index changes (an entry joins it), filing writes a NEW folder entry whose
`supersedes` names the folder it replaces; the old one stays.

Finding a subject means finding the subjects present in the record. No
subject is inferred from content.
"""
from __future__ import annotations

from dataclasses import dataclass

from .katie import (
    FOLDER_PREFIX, QUESTION_PREFIX, SUBJECT_REGRADE, SUBJECT_SESSION, KatieKernel, KatieRecord,
)
from .tempe import TempeSocket

# Subjects that are the record's own bookkeeping, not things said: never filed.
_NOT_FILED = (SUBJECT_REGRADE, SUBJECT_SESSION)


@dataclass(frozen=True)
class Filed:
    """One folder as filing left it."""

    subject: str
    kid: int | None
    event_id: str
    action: str  # "filed" (new), "refiled" (its index changed), "skipped" (unchanged)


def folder_subject(subject: str) -> str:
    return f"{FOLDER_PREFIX}{subject}"


def subjects(katie: KatieKernel) -> dict[str, list[KatieRecord]]:
    """Subject -> its entries, in record order, for every filed-able subject."""
    out: dict[str, list[KatieRecord]] = {}
    for e in katie.entries():
        # ELLE's question folders are hers, not subjects of the record.
        if e.subject in _NOT_FILED or e.subject.startswith((FOLDER_PREFIX, QUESTION_PREFIX)):
            continue
        out.setdefault(e.subject, []).append(e)
    return out


def folder_index(katie: KatieKernel, subject: str, entries: list[KatieRecord]) -> str:
    """The folder's case file: the subject, the count, and each entry's KID."""
    kids = [katie.kid_number(e.kid) for e in entries]
    shown = ", ".join(str(k) for k in kids if k is not None)
    unnumbered = sum(1 for k in kids if k is None)
    lines = [
        f"Curator folder: {subject}",
        f"entries: {len(entries)}",
        f"KIDs: {shown or 'none'}",
    ]
    if unnumbered:
        lines.append(f"unnumbered older entries: {unnumbered}")
    return "\n".join(lines)


def latest_folders(katie: KatieKernel) -> dict[str, KatieRecord]:
    """Subject -> its newest folder entry (the one nothing supersedes)."""
    out: dict[str, KatieRecord] = {}
    for e in katie.entries():
        if e.subject.startswith(FOLDER_PREFIX):
            out[e.subject[len(FOLDER_PREFIX):]] = e
    return out


def file_record(katie: KatieKernel, tempe: TempeSocket) -> list[Filed]:
    """File every subject in the record. Idempotent: an unchanged folder is skipped."""
    existing = latest_folders(katie)
    report: list[Filed] = []
    for subject, entries in subjects(katie).items():
        index = folder_index(katie, subject, entries)
        prior = existing.get(subject)
        if prior is not None and prior.content == index:
            report.append(Filed(subject, katie.kid_number(prior.kid), prior.event_id, "skipped"))
            continue
        folder = katie.register_folder(
            stamp=tempe.stamp(),
            subject=subject,
            content=index,
            reason=(f"Curator filed folder for {subject}" if prior is None
                    else f"Curator re-filed folder for {subject}: its index changed"),
            supersedes=prior.event_id if prior is not None else None,
        )
        report.append(Filed(subject, katie.kid_number(folder.kid), folder.event_id,
                            "filed" if prior is None else "refiled"))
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
