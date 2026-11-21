"""Show the engine block the model gets for one question, on a COPY of
the Frankenstein seed. Nothing is sent to a model and the seed is never
written: the turn runs on a temporary copy.

    python scripts/show_prompt.py "What did the creature learn watching the cottagers?"

Prints the engine block (EngineContext.to_text) and, under it, the ERIE
injection POST /chat returns (EngineContext.erie_text).
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.engines import EngineLoop  # noqa: E402

SEED = ROOT / "seeds" / "frankenstein"


def main(argv: list[str]) -> int:
    question = argv[0] if argv else "What did the creature learn watching the cottagers?"
    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp) / "entity"
        shutil.copytree(SEED, data)
        loop = EngineLoop(data_dir=data)
        loop.boot()
        ctx = loop.run(
            user_text=question, channel_id=1, trigger="connector", author_name="Audit UI",
            self_name="Frankenstein", self_description="the novel's creature",
        )
        out = sys.stdout
        out.reconfigure(encoding="utf-8")
        out.write("=== ENGINE BLOCK (system message) ===\n")
        out.write(ctx.to_text() + "\n\n")
        out.write("=== ERIE INJECTION (returned by POST /chat) ===\n")
        out.write(ctx.erie_text() + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
