"""Tests for ARCHE boot, the cartridge loader (flat + CHIMERA),
and the known-persons registry. No token, no network, no Discord.
"""
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.arche import boot_arche
from bot.known_persons import KNOWN_PERSONS, describe, known_persons_text
from bot.persona import compose_system_prompt, load_cartridge

REPO = Path(__file__).resolve().parent.parent


def test_known_persons_registry():
    assert KNOWN_PERSONS[1567893170962833508][0] == "ARCHETRON"
    assert KNOWN_PERSONS[1567844654722846760][0] == "Elara"
    assert KNOWN_PERSONS[1500742985783050280][0] == "Darren"
    assert "Elara" in describe(1567844654722846760)
    assert "the singer" in describe(1567844654722846760)
    assert describe(12345) is None
    text = known_persons_text()
    assert "ARCHETRON" in text and "Elara" in text and "Darren" in text
    assert "do not claim otherwise" in text


def test_chimera_example_loads_and_composes():
    persona = load_cartridge(REPO / "cartridges" / "chimera-example.json")
    assert persona.source == "chimera-0.6.0"
    assert persona.name == "Brunel"
    assert persona.command == "!brunel"
    assert persona.chimera_id == "brunel-example-0001"
    # The composer built the voice from ALL sections, not just
    # communication_style verbatim (the CHIMERA shim's limit).
    assert "Isambard Kingdom Brunel" in persona.system_prompt
    assert "Build it, then talk about it" in persona.system_prompt
    assert "Plain, short, direct" in persona.system_prompt
    assert "Do not pretend to know" in persona.system_prompt
    assert "No patience for ceremony" in persona.system_prompt
    assert persona.max_reply_chars == 600


def test_composer_skips_empty_sections():
    prompt = compose_system_prompt(
        name="Test", summary="A test persona.",
        communication_style="Plain.",
    )
    assert "You are Test. A test persona." in prompt
    assert "How you talk: Plain." in prompt
    assert "Boundaries" not in prompt
    assert "What matters to you" not in prompt


def test_chimera_missing_identity_fails(tmp_path):
    data = json.loads(
        (REPO / "cartridges" / "chimera-example.json").read_text()
    )
    del data["identity"]["display_name"]
    path = tmp_path / "bad-chimera.json"
    path.write_text(json.dumps(data))
    import pytest

    with pytest.raises(ValueError, match="display_name"):
        load_cartridge(path)


def test_arche_boot_resumes_same_kid(tmp_path):
    logger = logging.getLogger("test")
    persona = load_cartridge(REPO / "cartridges" / "archetron.json")
    data_dir = tmp_path / "archetron"
    boot1 = boot_arche(persona, data_dir, logger)
    assert boot1.resume.turns_total == 0
    assert len(boot1.resume.kid) == 32
    boot1.loop.run(
        user_text="hello", channel_id=1, trigger="reply",
        author_id=1500742985783050280, author_name="Darren",
    )
    # Second boot, same data dir: same KID, prior turn resumed.
    boot2 = boot_arche(persona, data_dir, logger)
    assert boot2.resume.kid == boot1.resume.kid
    assert boot2.resume.turns_total == 1
    assert boot2.loop.resume_turns(1)[0]["content"] == "hello"
