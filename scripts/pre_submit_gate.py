#!/usr/bin/env python
"""
Pre-submit safety gate.

MANDATORY call before clicking any submit/send/envoyer button.
Reads .apply-state/session.json and enforces that:
  1. A screenshot has been taken (step == screenshot_taken)
  2. The agent has explicitly confirmed readiness (submit_ready == true)
  3. Every recorded text fill matches its source exactly in the DOM
  4. The UTF-8 verification report is finalized for the active page_id

Exit codes:
  0 — gate passed, proceed with submit
  1 — gate blocked (missing step or not confirmed)
  2 — no session state found

Usage:
  python scripts/pre_submit_gate.py
  python scripts/pre_submit_gate.py --force   # bypass for emergency (logs warning)
"""

import sys
import json
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.utf8_integrity import validate_report_for_state

SESSION_PATH = Path(".apply-state/session.json")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="strict")
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Bypass gate (emergency use only)")
    args = parser.parse_args()

    if not SESSION_PATH.exists():
        print("⚠  No .apply-state/session.json found.", file=sys.stderr)
        print("   Run: python helpers.py state-write --step screenshot_taken ...", file=sys.stderr)
        sys.exit(2)

    try:
        state = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        print(f"⚠  Corrupt session.json: {e}", file=sys.stderr)
        sys.exit(2)

    step = state.get("step", "")
    submit_ready = state.get("submit_ready", False)
    agent = state.get("agent", "?")
    entreprise = state.get("entreprise", "?")
    poste = state.get("poste", "?")
    ats_type = state.get("ats_type", "?")

    utf8_ok, utf8_reason = validate_report_for_state(state)
    if not utf8_ok:
        print(f"GATE BLOCKED -- {utf8_reason}", file=sys.stderr)
        print(
            f"  Fill text with: python helpers.py fill-text --agent {agent} ...",
            file=sys.stderr,
        )
        print(
            f"  Then run: python helpers.py utf8-finalize --agent {agent} "
            f"--page-id {state.get('page_id', '?')}",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.force:
        print(f"⚠  GATE BYPASSED (--force): {entreprise} / {poste}", file=sys.stderr)
        print(f"   agent={agent} ats={ats_type} step={step}", file=sys.stderr)
        print(f"   {utf8_reason} (not bypassable)", file=sys.stderr)
        sys.exit(0)

    if step != "screenshot_taken":
        print(f"GATE BLOCKED -- step is '{step}', expected 'screenshot_taken'", file=sys.stderr)
        print(f"  Take screenshot first:", file=sys.stderr)
        print(f"    playwright-cli -s={agent}-wttj screenshot", file=sys.stderr)
        print(f"  Then update state:", file=sys.stderr)
        print(f"    python helpers.py state-write --agent {agent} --step screenshot_taken \\", file=sys.stderr)
        print(f"      --page-id {state.get('page_id', '?')} --submit-ready", file=sys.stderr)
        sys.exit(1)

    if not submit_ready:
        print(f"GATE BLOCKED -- submit_ready=false for {entreprise}", file=sys.stderr)
        print(f"  Confirm readiness:", file=sys.stderr)
        print(f"    python helpers.py state-write --agent {agent} --step screenshot_taken \\", file=sys.stderr)
        print(f"      --page-id {state.get('page_id', '?')} --submit-ready", file=sys.stderr)
        sys.exit(1)

    # Gate passed
    print("GATE PASSED")
    print(f"  Offer   : {entreprise} -- {poste}")
    print(f"  ATS     : {ats_type}")
    print(f"  Agent   : {agent}")
    print(f"  Page ID : {state.get('page_id', '?')}")
    print(f"  Encoding: {utf8_reason}")
    sys.exit(0)


if __name__ == "__main__":
    main()
