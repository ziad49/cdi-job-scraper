#!/usr/bin/env python
"""
Claude Code PreToolUse hook — submit safety gate.

Receives tool call data on stdin as JSON (Claude Code hook protocol).
Only activates when the Bash command matches a playwright-cli submit pattern.
Exits 0 (allow) or 2 (block with message) per Claude Code hook spec.

Patterns that trigger the gate:
  playwright-cli ... click ... (when session.json step == screenshot_taken but submit_ready == false)
  playwright-cli ... press "Enter"

This is intentionally narrow — we don't want to block every click, only those
that look like form submissions. The gate checks session.json state.
"""

import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.utf8_integrity import validate_report_for_state

SESSION_PATH = Path(".apply-state/session.json")

SUBMIT_PATTERNS = [
    "envoyer",
    "soumettre",
    "submit",
    "send application",
    "postuler",
    "apply",
    "candidater",
    "valider",
    "confirmer",
]


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="strict")
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        sys.exit(0)  # can't parse → allow (fail open)

    tool_name = data.get("tool_name", "")
    if tool_name != "Bash":
        sys.exit(0)

    command = ""
    tool_input = data.get("tool_input", {})
    if isinstance(tool_input, dict):
        command = tool_input.get("command", "")
    if not command:
        sys.exit(0)

    # Only inspect playwright-cli commands
    if "playwright-cli" not in command:
        sys.exit(0)

    # Check if this looks like a submit-related action
    cmd_lower = command.lower()
    is_submit_click = "click" in cmd_lower and any(p in cmd_lower for p in SUBMIT_PATTERNS)
    is_enter_press = 'press "enter"' in cmd_lower or "press 'enter'" in cmd_lower

    if not (is_submit_click or is_enter_press):
        sys.exit(0)  # not a submit action → allow

    # It's a submit action — check the gate
    if not SESSION_PATH.exists():
        # A submit without state cannot prove screenshot or text integrity.
        print(json.dumps({
            "decision": "block",
            "reason": "SUBMIT BLOCKED: no .apply-state/session.json"
        }, ensure_ascii=False))
        sys.exit(2)

    try:
        state = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        print(json.dumps({
            "decision": "block",
            "reason": "SUBMIT BLOCKED: session.json is not valid UTF-8 JSON"
        }, ensure_ascii=False))
        sys.exit(2)

    submit_ready = state.get("submit_ready", False)
    step = state.get("step", "")

    utf8_ok, utf8_reason = validate_report_for_state(state)

    if submit_ready and step == "screenshot_taken" and utf8_ok:
        # Gate passed — allow
        sys.exit(0)

    # Gate blocked
    msg = (
        f"⛔ SUBMIT GATE BLOCKED\n"
        f"   step={step} | submit_ready={submit_ready}\n"
        f"   utf8={utf8_reason}\n"
        f"   Run: python scripts/pre_submit_gate.py  to check what's missing.\n"
        f"   Finalize: python helpers.py utf8-finalize --agent {state.get('agent', 'solo')} "
        f"--page-id {state.get('page_id', '?')}\n"
        f"   Then: python helpers.py state-write --step screenshot_taken --submit-ready ..."
    )
    print(json.dumps({"decision": "block", "reason": msg}, ensure_ascii=False))
    sys.exit(2)


if __name__ == "__main__":
    main()
