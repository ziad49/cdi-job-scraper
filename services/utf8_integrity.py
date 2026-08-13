"""UTF-8 integrity checks for application text and pre-submit evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPORT_SCHEMA = 1
DEFAULT_STATE_DIR = Path(".apply-state")

UTF8_TEST_VALUES = (
    "Développeur",
    "expérience",
    "école d'ingénieur",
    "Île-de-France",
    "43 000 € brut annuel",
)

_MOJIBAKE_MARKERS = (
    "\ufffd",
    "Ã©", "Ã¨", "Ãª", "Ã«", "Ã ", "Ã¢", "Ã¤",
    "Ã¹", "Ã»", "Ã¼", "Ã´", "Ã¶", "Ã®", "Ã¯", "Ã§",
    "Ã‰", "Ãˆ", "Ã€", "Ã‡", "Å“", "Å’",
    "â€™", "â€˜", "â€“", "â€”", "â€œ", "â€",
    "├®", "├¿", "├ç", "┬·", "┬€",
)
_QUESTION_IN_WORD = re.compile(r"(?<=[^\W\d_])\?(?=[^\W\d_])", re.UNICODE)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_agent(agent: str) -> str:
    safe = re.sub(r"[^a-z0-9_-]+", "-", (agent or "solo").strip().lower()).strip("-")
    return safe or "solo"


def report_path(agent: str, state_dir: Path | str = DEFAULT_STATE_DIR) -> Path:
    return Path(state_dir) / f"utf8-{_safe_agent(agent)}.json"


def contains_unicode(text: str) -> bool:
    return any(ord(char) > 127 for char in text)


def corruption_reasons(text: str, *, source: bool = False) -> list[str]:
    reasons = [f"mojibake:{marker!r}" for marker in _MOJIBAKE_MARKERS if marker in text]
    if source and _QUESTION_IN_WORD.search(text):
        reasons.append("question-mark-inside-word")
    return reasons


def compare_text(expected: str, actual: str) -> dict[str, Any]:
    """Compare source and DOM values without normalization or lossy conversion."""
    source_reasons = corruption_reasons(expected, source=True)
    actual_reasons = corruption_reasons(actual)
    if contains_unicode(expected) and "?" in actual and "?" not in expected:
        actual_reasons.append("unicode-replaced-by-question-mark")

    exact = expected == actual
    reasons = list(source_reasons)
    if not exact:
        reasons.append("dom-value-differs-from-source")
        reasons.extend(actual_reasons)

    return {
        "exact": exact and not source_reasons,
        "source_contains_unicode": contains_unicode(expected),
        "source_reasons": source_reasons,
        "actual_reasons": actual_reasons,
        "reasons": list(dict.fromkeys(reasons)),
        "source_sha256": hashlib.sha256(expected.encode("utf-8")).hexdigest(),
        "actual_sha256": hashlib.sha256(actual.encode("utf-8")).hexdigest(),
    }


def _read_report(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _write_json_utf8(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        errors="strict",
    )
    os.replace(temporary, path)


def record_form_check(
    *,
    agent: str,
    page_id: str,
    label: str,
    target: str,
    expected: str,
    actual: str,
    state_dir: Path | str = DEFAULT_STATE_DIR,
) -> dict[str, Any]:
    """Record one exact source/DOM comparison and invalidate finalization."""
    if not page_id:
        raise ValueError("page_id is required for UTF-8 verification")

    path = report_path(agent, state_dir)
    report = _read_report(path)
    if not report or report.get("page_id") != page_id:
        report = {
            "schema": REPORT_SCHEMA,
            "agent": _safe_agent(agent),
            "page_id": page_id,
            "status": "pending",
            "complete": False,
            "checks": [],
        }

    result = compare_text(expected, actual)
    check = {
        "label": label or target,
        "target": target,
        "checked_at": _utc_now(),
        **result,
    }
    if not result["exact"]:
        check["expected_preview"] = expected[:200]
        check["actual_preview"] = actual[:200]

    checks = [
        item for item in report.get("checks", [])
        if not (item.get("label") == check["label"] and item.get("target") == target)
    ]
    checks.append(check)
    report["checks"] = checks
    report["status"] = "passed" if all(item.get("exact") for item in checks) else "failed"
    report["complete"] = False
    report.pop("completed_at", None)
    report["updated_at"] = _utc_now()
    _write_json_utf8(path, report)
    return check


def finalize_report(
    *, agent: str, page_id: str, state_dir: Path | str = DEFAULT_STATE_DIR
) -> Path:
    path = report_path(agent, state_dir)
    report = _read_report(path)
    if not report:
        raise RuntimeError(f"UTF-8 report missing: {path}")
    if report.get("page_id") != page_id:
        raise RuntimeError("UTF-8 report belongs to another offer")
    checks = report.get("checks") or []
    if not checks:
        raise RuntimeError("UTF-8 report has no verified text fields")
    failures = [item for item in checks if not item.get("exact")]
    if failures or report.get("status") != "passed":
        labels = ", ".join(item.get("label", "?") for item in failures) or "unknown"
        raise RuntimeError(f"UTF-8 verification failed for: {labels}")

    report["complete"] = True
    report["completed_at"] = _utc_now()
    report["updated_at"] = report["completed_at"]
    _write_json_utf8(path, report)
    return path


def validate_report_for_state(
    state: dict[str, Any], state_dir: Path | str = DEFAULT_STATE_DIR
) -> tuple[bool, str]:
    agent = _safe_agent(str(state.get("agent") or "solo"))
    page_id = str(state.get("page_id") or "")
    path = report_path(agent, state_dir)
    report = _read_report(path)
    if not report:
        return False, f"UTF-8 verification report missing or unreadable: {path}"
    if report.get("agent") != agent or report.get("page_id") != page_id:
        return False, "UTF-8 verification report does not match the active agent/page_id"
    if report.get("status") != "passed" or report.get("complete") is not True:
        return False, "UTF-8 verification is not finalized successfully"
    checks = report.get("checks") or []
    if not checks:
        return False, "UTF-8 verification contains no text-field checks"
    failed = [item.get("label", "?") for item in checks if not item.get("exact")]
    if failed:
        return False, "UTF-8 mismatch in: " + ", ".join(failed)
    return True, f"UTF-8 verified ({len(checks)} text field(s))"


def audit_utf8_file(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return [f"invalid-utf8:{exc.start}"]
    reasons = corruption_reasons(text, source=path.suffix.lower() in {".txt", ".md", ".json"})
    return list(dict.fromkeys(reasons))

