from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
AGENTS_MD = ROOT / "AGENTS.md"
CLAUDE_MD = ROOT / "CLAUDE.md"
PLAYBOOK_MD = ROOT / "memory" / "codex-playbook.md"

SHARED_MARKER = "## Mémoire partagée Codex <> Claude"
CANONICAL_DIRECTIVE = "AGENTS.md"


def _extract_shared_block(text: str) -> str:
    match = re.search(
        rf"{re.escape(SHARED_MARKER)}\n(.*?)(?:\n## |\Z)",
        text,
        flags=re.S,
    )
    assert match, f"Shared memory block not found in AGENTS.md: {SHARED_MARKER}"
    lines = [line.rstrip() for line in match.group(1).splitlines()]
    cleaned = "\n".join(line.strip() for line in lines).strip()
    return cleaned


def test_agents_md_has_shared_block():
    """AGENTS.md is the canonical source — it must contain the shared block."""
    text = AGENTS_MD.read_text(encoding="utf-8")
    assert SHARED_MARKER in text, f"AGENTS.md must contain '{SHARED_MARKER}'"


def test_claude_md_points_to_agents():
    """CLAUDE.md must direct readers to AGENTS.md, not duplicate rules."""
    text = CLAUDE_MD.read_text(encoding="utf-8")
    assert CANONICAL_DIRECTIVE in text, "CLAUDE.md must reference AGENTS.md as canonical source"


def test_playbook_points_to_agents():
    """codex-playbook.md must direct readers to AGENTS.md, not duplicate rules."""
    text = PLAYBOOK_MD.read_text(encoding="utf-8")
    assert CANONICAL_DIRECTIVE in text, "codex-playbook.md must reference AGENTS.md"


def test_shared_memory_block_mentions_all_sync_targets():
    """AGENTS.md canonical block must name all files that reference it."""
    block = _extract_shared_block(AGENTS_MD.read_text(encoding="utf-8"))
    assert "AGENTS.md" in block
    assert "CLAUDE.md" in block
    assert "memory/codex-playbook.md" in block
    assert ".claude/skills/playwright-cli/SKILL.md" in block
