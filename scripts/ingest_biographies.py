"""Append the persona biographies to the Frankenstein seed (Darren, Nov 22).

Run from the repo root:

    python scripts/ingest_biographies.py

Two Wikipedia entries become biographies for two of the three voices:
Movie (Frankenstein, 1931 film) and Young Frankenstein (1974). Book needs
none: the novel already in the seed is its biography. Each entry is
fetched from its canonical page, which must answer 200 with a first
heading naming the film, the way ingest_frankenstein.py proves the
Gutenberg header names eBook 41445. The text is Wikipedia's own plain-text
rendering of that same page (the API's plain extract), stored verbatim.

The seed is APPENDED, never rebuilt: the script boots a kernel on a COPY
of seeds/frankenstein/, appends the two records through register_source
(source type "biography", MATURE at 8), stamped now by TEMPE, verifies the
chain, re-reads it with a fresh kernel, and only then writes the four seed
files back. The 27 novel entries keep their stamps and KIDs (1-27); the
biographies are born KID 28 (movie) and KID 29 (young-frankenstein).
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.engines.katie import BIOGRAPHY_PREFIX, KIDMAP_FILE, KatieKernel  # noqa: E402
from bot.engines.tempe import TempeSocket  # noqa: E402

SEED_DIR = ROOT / "seeds" / "frankenstein"
SEED_FILES = ("k-record.jsonl", "katie-state.json", "tempe-state.json", KIDMAP_FILE)
SEED_ENTRIES = 27  # the novel: Letters I-IV, Chapters 1-23
AUTHOR = "Wikipedia"
UA = {"User-Agent": "hackenstein-ingest/1 (persona biographies)"}


@dataclass(frozen=True)
class Biography:
    register: str
    url: str
    title: str  # the page's first heading, exactly
    must_name: str  # a phrase the first sentence must carry
    reason: str

    @property
    def subject(self) -> str:
        return f"{BIOGRAPHY_PREFIX}{self.register}"


BIOGRAPHIES = (
    Biography("movie", "https://en.wikipedia.org/wiki/Frankenstein_(1931)", "Frankenstein (1931 film)",
              "1931 American", "ingest: frankenstein 1931 film biography, Wikipedia"),
    Biography("young-frankenstein", "https://en.wikipedia.org/wiki/Young_Frankenstein", "Young Frankenstein",
              "1974 American", "ingest: young frankenstein 1974 biography, Wikipedia"),
)


class IngestError(Exception):
    """The page, the text or the seed is not what the order allows."""


def first_heading(html: str) -> str:
    m = re.search(r'<h1[^>]*id="firstHeading"[^>]*>(.*?)</h1>', html, re.S)
    if m is None:
        raise IngestError("no first heading on the page")
    return re.sub(r"<[^>]+>", "", m.group(1)).strip()


def check_page(bio: Biography, html: str, text: str) -> None:
    """The page names the film, and the text is that page's article."""
    heading = first_heading(html)
    if heading != bio.title:
        raise IngestError(f"{bio.url}: first heading is {heading!r}, not {bio.title!r}")
    first = text.strip().split("\n", 1)[0]
    if bio.must_name not in first:
        raise IngestError(f"{bio.title}: the first sentence does not name the {bio.must_name} film")


def _get(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.status, r.read().decode("utf-8")


def fetch(bio: Biography) -> str:
    """The verified page's plain text."""
    status, html = _get(bio.url)
    if status != 200:
        raise IngestError(f"{bio.url}: HTTP {status}")
    api = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
        "action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1,
        "titles": first_heading(html), "format": "json", "formatversion": 2,
    })
    _s, body = _get(api)
    page = json.loads(body)["query"]["pages"][0]
    if page.get("title") != bio.title:
        raise IngestError(f"the plain text is for {page.get('title')!r}, not {bio.title!r}")
    text = str(page.get("extract", "")).strip()
    if not text:
        raise IngestError(f"{bio.title}: empty article text")
    check_page(bio, html, text)
    return text


def append_biographies(seed: Path, texts: dict[str, str], out: Path) -> list[int]:
    """Append the biographies to a copy of `seed`; write the seed files to `out`.

    Refuses a seed that is not exactly the novel (27 entries, no biography).
    Returns the biographies' KID numbers.
    """
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "seed"
        shutil.copytree(seed, work)
        tempe = TempeSocket(state_path=work / "tempe-state.json")
        katie = KatieKernel(data_dir=work)
        kid = katie.boot(birth_tick=tempe.tick)
        before = katie.entries()
        if any(e.subject.startswith(BIOGRAPHY_PREFIX) for e in before):
            raise IngestError("the seed already holds a biography")
        if len(before) != SEED_ENTRIES:
            raise IngestError(f"the seed holds {len(before)} entries, not the novel's {SEED_ENTRIES}")
        kept = [e.to_line() for e in before]
        for bio in BIOGRAPHIES:
            katie.register_source(
                stamp=tempe.stamp(), subject=bio.subject, content=texts[bio.register],
                author_name=AUTHOR, reason=bio.reason, evidence=[bio.url],
                channel_id=0, source_type="biography",
            )
        ok, detail = katie.verify_chain()
        if not ok:
            raise IngestError(f"verify_chain failed: {detail}")
        fresh = KatieKernel(data_dir=work)
        fresh.boot(birth_tick=0)
        entries = fresh.entries()
        if [e.to_line() for e in entries[:SEED_ENTRIES]] != kept:
            raise IngestError("a novel entry changed")
        bios = entries[SEED_ENTRIES:]
        if [e.subject for e in bios] != [b.subject for b in BIOGRAPHIES]:
            raise IngestError("the biographies did not land in order")
        if any((e.state, e.authority) != ("MATURE", 8) for e in bios):
            raise IngestError("a biography did not enter MATURE at 8")
        if fresh.kid.tag != kid.tag or not fresh.verify_chain()[0]:
            raise IngestError("the fresh boot did not read the same chain")
        numbers = [fresh.kid_number(e.kid) for e in bios]
        out.mkdir(parents=True, exist_ok=True)
        for name in SEED_FILES:
            shutil.copyfile(work / name, out / name)
        print(f"verified: {detail}")
        return numbers


def main() -> int:
    try:
        texts = {}
        for bio in BIOGRAPHIES:
            texts[bio.register] = fetch(bio)
            print(f"source: {bio.url} ({bio.title}, {len(texts[bio.register])} chars)")
        numbers = append_biographies(SEED_DIR, texts, SEED_DIR)
    except (IngestError, OSError) as exc:
        print(f"ingest error: {exc}", file=sys.stderr)
        return 1
    print(f"seed written: {SEED_DIR} biography KIDs {numbers}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
