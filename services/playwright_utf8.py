"""Safe text filling through playwright-cli with exact DOM verification."""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
from pathlib import Path

from services.utf8_integrity import corruption_reasons, record_form_check


_DOM_VALUE_AS_BASE64 = (
    "el => { const value = ('value' in el) ? String(el.value) : "
    "String(el.innerText ?? el.textContent ?? ''); "
    "const bytes = new TextEncoder().encode(value); let binary = ''; "
    "for (const byte of bytes) binary += String.fromCharCode(byte); "
    "return btoa(binary); }"
)
_BASE64_LINE = re.compile(r"^[A-Za-z0-9+/]*={0,2}$")


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    })
    return env


def _resolve_cli() -> str:
    executable = shutil.which("playwright-cli")
    if not executable:
        raise RuntimeError("playwright-cli is not available on PATH")
    return executable


def _run_cli(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_resolve_cli(), *arguments],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        env=_subprocess_env(),
        shell=False,
    )


def _decode_raw_base64(output: str) -> str:
    candidates = [line.strip() for line in output.splitlines() if line.strip()]
    for candidate in reversed(candidates):
        if _BASE64_LINE.fullmatch(candidate):
            try:
                return base64.b64decode(candidate, validate=True).decode("utf-8", errors="strict")
            except (ValueError, UnicodeDecodeError):
                continue
    raise RuntimeError("playwright-cli did not return a valid UTF-8 DOM value")


def fill_text_verified(
    *,
    agent: str,
    session: str,
    target: str,
    value: str,
    page_id: str,
    label: str = "",
) -> dict:
    """Fill through the native CLI, read the DOM value, and record exact equality."""
    source_issues = corruption_reasons(value, source=True)
    if source_issues:
        check = record_form_check(
            agent=agent,
            page_id=page_id,
            label=label or target,
            target=target,
            expected=value,
            actual="",
        )
        raise RuntimeError("Corrupt source text blocked: " + ", ".join(source_issues))

    fill = _run_cli([f"-s={session}", "fill", target, value])
    if fill.returncode != 0:
        raise RuntimeError(f"playwright-cli fill failed ({fill.returncode}): {fill.stderr.strip()}")

    readback = _run_cli([f"-s={session}", "--raw", "eval", _DOM_VALUE_AS_BASE64, target])
    if readback.returncode != 0:
        raise RuntimeError(
            f"playwright-cli DOM readback failed ({readback.returncode}): {readback.stderr.strip()}"
        )
    actual = _decode_raw_base64(readback.stdout)
    check = record_form_check(
        agent=agent,
        page_id=page_id,
        label=label or target,
        target=target,
        expected=value,
        actual=actual,
    )
    if not check["exact"]:
        reasons = ", ".join(check["reasons"]) or "DOM mismatch"
        raise RuntimeError(f"UTF-8 verification blocked submit: {reasons}")
    return check


def read_value_file(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8", errors="strict")

