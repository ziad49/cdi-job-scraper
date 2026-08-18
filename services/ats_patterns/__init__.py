"""ATS Pattern Library — unified interface for auto-apply across known ATS.

Usage:
    from services.ats_patterns import apply_to_ats
    result = apply_to_ats(url, session='claude-wttj')
    # result = {'ok': True/False, 'finalUrl': '...', 'ats': 'lever', 'action': 'auto_apply', 'reason': ...}
"""
from __future__ import annotations
import json
import subprocess
import os

import config

from .detector import detect, classify

PW = r"playwright-cli"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_PROFILE = {
    "firstname": config.CANDIDATE_FIRST_NAME or "",
    "lastname": config.CANDIDATE_LAST_NAME or "",
    "email": config.CANDIDATE_EMAIL or "",
    "phone": config.CANDIDATE_PHONE or "",
    "linkedin": config.CANDIDATE_LINKEDIN_URL or "",
}

CV_VISUAL = config.CANDIDATE_CV_PATH or ""
CV_ATS = config.CANDIDATE_CV_PATH or ""
LDM_PATH = os.path.join(
    ROOT,
    ".playwright-cli-claude",
    f"LDM_{config.CANDIDATE_FILENAME_SLUG}.pdf",
)
LDM_TEXT = ""
ldm_txt_path = os.path.join(ROOT, ".playwright-cli-claude", "ldm_text.txt")
if os.path.exists(ldm_txt_path):
    with open(ldm_txt_path, "r", encoding="utf-8") as f:
        LDM_TEXT = f.read()


def _run_pattern_js(js: str, session: str, timeout: int = 90) -> dict:
    proc = subprocess.run(
        [PW, "--raw", f"-s={session}", "run-code", js],
        capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="strict"
    )
    out = (proc.stdout or "").strip()
    if out.startswith("{") and out.endswith("}"):
        try:
            return json.loads(out)
        except Exception:
            pass
    return {"ok": False, "err": "parse", "raw_stdout": out[:300]}


def apply_to_ats(url: str, session: str = "claude-wttj", cv_path: str | None = None) -> dict:
    """Auto-apply to a job URL via the detected ATS pattern.

    Returns:
        dict with keys: ok, ats, action, finalUrl, reason (if failed)
    """
    info = classify(url)
    ats = info["ats"]
    action = info["action"]
    result = {**info, "ok": False}

    # These legacy builders fill and submit inside one monolithic JavaScript
    # command. That leaves no boundary for exact DOM readback, utf8-finalize,
    # screenshot and pre_submit_gate.py. Keep them fail-closed until migrated
    # to helpers.py fill-text and a separate gated submit command.
    result["reason"] = "legacy_one_shot_pattern_blocked_utf8_gate_required"
    return result

    if action == "faisable_main":
        result["reason"] = f"ATS {ats} known hard-blocked (Workday/SR/etc)"
        return result

    cv = cv_path or CV_VISUAL  # default visual

    if ats == "lever":
        from . import lever
        js = lever.build_js(url, DEFAULT_PROFILE, cv, LDM_TEXT)
        res = _run_pattern_js(js, session)
        return {**result, **res}
    elif ats == "greenhouse":
        from . import greenhouse
        js = greenhouse.build_js(url, DEFAULT_PROFILE, cv, LDM_TEXT)
        res = _run_pattern_js(js, session)
        return {**result, **res}
    elif ats == "teamtailor":
        from . import teamtailor
        js = teamtailor.build_js(url, DEFAULT_PROFILE, cv, LDM_TEXT)
        res = _run_pattern_js(js, session)
        return {**result, **res}
    elif ats == "werecruit":
        from . import werecruit
        js = werecruit.build_js(url, DEFAULT_PROFILE, cv, LDM_PATH if os.path.exists(LDM_PATH) else "")
        res = _run_pattern_js(js, session)
        return {**result, **res}
    elif ats == "aplitrak":
        from . import aplitrak
        js = aplitrak.build_js(url, DEFAULT_PROFILE, cv, LDM_PATH if os.path.exists(LDM_PATH) else "")
        res = _run_pattern_js(js, session)
        return {**result, **res}
    elif ats == "altays":
        from . import altays
        js = altays.build_js(url, DEFAULT_PROFILE, cv, LDM_PATH if os.path.exists(LDM_PATH) else "")
        res = _run_pattern_js(js, session)
        return {**result, **res}
    elif ats == "taleez":
        from . import taleez
        js = taleez.build_js(url, DEFAULT_PROFILE, cv, LDM_TEXT)
        res = _run_pattern_js(js, session)
        return {**result, **res}
    elif ats == "softy_pro":
        from . import softy_pro
        js = softy_pro.build_js(url, DEFAULT_PROFILE, cv, LDM_PATH if os.path.exists(LDM_PATH) else "")
        res = _run_pattern_js(js, session, timeout=150)
        return {**result, **res}
    else:
        # Best effort or vision fallback (not implemented yet)
        result["reason"] = f"Pattern not implemented for {ats}, action={action}"
        return result


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: py services/ats_patterns/__init__.py <url>")
        sys.exit(1)
    print(json.dumps(apply_to_ats(sys.argv[1]), indent=2, ensure_ascii=False))
