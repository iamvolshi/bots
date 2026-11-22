"""Seed the K-record with the 1818 Frankenstein (Project Gutenberg #41445).

Run from the repo root:

    python scripts/ingest_frankenstein.py

It fetches eBook 41445 (canonical URL first, then the PGLAF mirror),
proves the header names eBook 41445, strips the Gutenberg header and
footer, and splits the novel on its own headings into 27 chunks:
Letters I-IV, then Vol. I Chapters I-VII, Vol. II Chapters I-IX and
Vol. III Chapters I-VII, numbered 1-23 straight through. Volume title
pages, the half-title, mottoes and "END OF VOL." lines stay out of
the chunks.

Each chunk goes in through KatieKernel.register_source on a fresh
scratch dir, stamped now by TEMPE (never backdated). The chain is
verified, a fresh kernel re-reads it, and only then are the record
files copied into seeds/frankenstein/.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.engines.katie import KIDMAP_FILE, KatieKernel  # noqa: E402
from bot.engines.tempe import TempeSocket  # noqa: E402

EBOOK = "41445"
CANONICAL_URL = "https://www.gutenberg.org/files/41445/41445-8.txt"
MIRROR_URL = "https://gutenberg.pglaf.org/4/1/4/4/41445/41445-0.txt"
SEED_DIR = ROOT / "seeds" / "frankenstein"
# The files the connector copies in on boot. tempe-state.json carries
# the tick on, so the first live turn stamps after the last chapter;
# kidmap.jsonl registers each chapter's own KID (numbers 1-27).
SEED_FILES = ("k-record.jsonl", "katie-state.json", "tempe-state.json", KIDMAP_FILE)

EXPECTED_CHUNKS = 27
VOLUME_CHAPTERS = (7, 9, 7)  # 1818: Vol. I, II, III
AUTHOR = "Mary Shelley"
REASON = "ingest: frankenstein novel, Gutenberg 41445"

_START = re.compile(
    r"^\*\*\* ?START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK[^\n]*$", re.M
)
_END = re.compile(
    r"^\*\*\* ?END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK[^\n]*$", re.M
)
_HEADING = re.compile(r"^(LETTER|CHAPTER) ([IVXL]+)\.[ \t]*$", re.M)
# Where a chunk's novel text stops: an "END OF VOL." line, or a title
# page ("FRANKENSTEIN;" on its own line: the half-title before Vol. I
# Chapter I, and each new volume's title page and motto).
_BACK_MATTER = re.compile(r"^(?:[ \t]*END OF VOL\.|FRANKENSTEIN;[ \t]*$)", re.M)
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50}


class IngestError(Exception):
    """The source or the split is not what the order allows."""


def roman(numeral: str) -> int:
    total = 0
    for i, ch in enumerate(numeral):
        value = _ROMAN[ch]
        nxt = _ROMAN[numeral[i + 1]] if i + 1 < len(numeral) else 0
        total += -value if value < nxt else value
    return total


def check_header(text: str) -> None:
    """The file's own Gutenberg header must name eBook 41445."""
    start = _START.search(text)
    if start is None:
        raise IngestError("no Project Gutenberg START marker")
    header = text[: start.end()]
    if not re.search(rf"(?:EBOOK|EBook #|eBook #)\s*{EBOOK}\b", header):
        raise IngestError(f"header does not name eBook {EBOOK}")


def strip_gutenberg(text: str) -> str:
    """The novel between the START and END markers, nothing else."""
    start = _START.search(text)
    end = _END.search(text)
    if start is None or end is None or end.start() < start.end():
        raise IngestError("Project Gutenberg START/END markers not found")
    return text[start.end(): end.start()]


def split_novel(body: str) -> list[dict]:
    """Split on the novel's own headings into exactly 27 chunks.

    Each chunk runs from its heading to the next heading. Anything
    from an "END OF VOL." line or a title page on (the half-title, the
    next volume's title page and motto) is cut off the chunk before it. The preface and the
    title pages before LETTER I are not chunks.
    """
    body = body.replace("\r\n", "\n")
    heads = list(_HEADING.finditer(body))
    chunks: list[dict] = []
    letters = chapters = 0
    for i, head in enumerate(heads):
        stop = heads[i + 1].start() if i + 1 < len(heads) else len(body)
        text = body[head.start(): stop]
        cut = _BACK_MATTER.search(text)
        if cut is not None:
            text = text[: cut.start()]
        text = text.strip()
        kind, number = head.group(1), roman(head.group(2))
        if kind == "LETTER":
            letters += 1
            if chapters or number != letters:
                raise IngestError(f"letter out of order: {head.group(0)}")
            n, label = letters, "Letter"
        else:
            chapters += 1
            n, label = chapters, "Chapter"
        chunks.append({
            "subject": f"frankenstein-{label.lower()}-{n}",
            "evidence": [f"Project Gutenberg {EBOOK}, {label} {n}"],
            "heading": head.group(0).strip(),
            "content": text,
        })
    if len(chunks) != EXPECTED_CHUNKS:
        raise IngestError(
            f"split gave {len(chunks)} chunks, expected {EXPECTED_CHUNKS}"
        )
    if letters != 4:
        raise IngestError(f"split gave {letters} letters, expected 4")
    # Chapter numbers restart per volume: I-VII, I-IX, I-VII.
    numbers = [roman(h.group(2)) for h in heads if h.group(1) == "CHAPTER"]
    want = [n for count in VOLUME_CHAPTERS for n in range(1, count + 1)]
    if numbers != want:
        raise IngestError(f"chapter headings {numbers} are not 1818's {want}")
    for chunk in chunks:
        if not chunk["content"] or chunk["content"] == chunk["heading"]:
            raise IngestError(f"{chunk['subject']} is empty")
    return chunks


def fetch(urls: tuple[str, ...] = (CANONICAL_URL, MIRROR_URL),
          tries: int = 2) -> tuple[str, str]:
    """(text, url used). Canonical first; a mirror only if its header
    proves eBook 41445."""
    errors = []
    for url in urls:
        for attempt in range(tries):
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "hackenstein-ingest/1"}
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    raw = resp.read()
            except OSError as exc:
                errors.append(f"{url}: {exc}")
                if attempt + 1 < tries:
                    time.sleep(3)
                continue
            # -8.txt is ISO-8859-1; -0.txt is UTF-8.
            enc = "latin-1" if url.endswith("-8.txt") else "utf-8"
            text = raw.decode(enc)
            check_header(text)
            return text, url
    raise IngestError("no source reachable: " + "; ".join(errors))


def ingest(chunks: list[dict], work_dir: Path) -> str:
    """Append the chunks on an empty dir, verify, re-read. Returns the KID tag."""
    if (work_dir / "k-record.jsonl").exists():
        raise IngestError(f"{work_dir} already holds a record")
    tempe = TempeSocket(state_path=work_dir / "tempe-state.json")
    katie = KatieKernel(data_dir=work_dir)
    kid = katie.boot(birth_tick=tempe.tick)
    for chunk in chunks:
        katie.register_source(
            stamp=tempe.stamp(),
            subject=chunk["subject"],
            content=chunk["content"],
            author_name=AUTHOR,
            reason=REASON,
            evidence=chunk["evidence"],
            channel_id=0,
            source_type="book",  # a book is a known object: MATURE at 8
        )
    ok, detail = katie.verify_chain()
    if not ok:
        raise IngestError(f"verify_chain failed: {detail}")
    fresh = KatieKernel(data_dir=work_dir)
    fresh.boot(birth_tick=TempeSocket(state_path=work_dir / "tempe-state.json").tick)
    ok, detail = fresh.verify_chain()
    if not ok or len(fresh.entries()) != EXPECTED_CHUNKS:
        raise IngestError(f"fresh boot read {len(fresh.entries())}: {detail}")
    if [e.subject for e in fresh.entries()] != [c["subject"] for c in chunks]:
        raise IngestError("fresh boot read the chunks out of order")
    if fresh.kid.tag != kid.tag:
        raise IngestError("fresh boot minted a different KID")
    # One chunk, one thing, one KID: numbers 1-27 in birth order, none
    # of them the kernel's own KID.
    numbers = [fresh.kid_number(e.kid) for e in fresh.entries()]
    if numbers != list(range(1, EXPECTED_CHUNKS + 1)):
        raise IngestError(f"chapter KIDs are not 1-{EXPECTED_CHUNKS}: {numbers}")
    if any((e.state, e.authority) != ("MATURE", 8) for e in fresh.entries()):
        raise IngestError("a chunk did not enter as a book (MATURE, 8)")
    if any(e.kid == kid.tag for e in fresh.entries()):
        raise IngestError("a chunk carries the kernel's KID")
    print(f"verified: {detail}")
    return kid.tag


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed-dir", type=Path, default=SEED_DIR)
    args = parser.parse_args(argv)
    try:
        text, url = fetch()
        print(f"source: {url}")
        if url != CANONICAL_URL:
            print(f"mirror used: {url} (header names eBook {EBOOK})")
        chunks = split_novel(strip_gutenberg(text))
        print(f"chunks: {len(chunks)}")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            kid = ingest(chunks, work)
            args.seed_dir.mkdir(parents=True, exist_ok=True)
            for name in SEED_FILES:
                shutil.copyfile(work / name, args.seed_dir / name)
    except IngestError as exc:
        print(f"ingest error: {exc}", file=sys.stderr)
        return 1
    print(f"seed written: {args.seed_dir} kid={kid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
