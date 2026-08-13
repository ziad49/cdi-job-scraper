#!/usr/bin/env python
"""Non-submitting UTF-8 validation for the application workflow."""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright

from services.ldm_generator import _render_pdf
from services import playwright_utf8
from services.utf8_integrity import (
    UTF8_TEST_VALUES,
    compare_text,
    corruption_reasons,
    finalize_report,
    validate_report_for_state,
)


EXTRA_CHARACTERS = "é è ê ë à â ä ù û ü ô ö î ï ç œ É È À Ç ’ ' – —"


def _browser_probe(cdp_url: str) -> list[dict]:
    checks = []
    playwright = sync_playwright().start()
    page = None
    try:
        browser = playwright.chromium.connect_over_cdp(cdp_url)
        if not browser.contexts:
            raise RuntimeError("Chrome CDP has no browser context")
        page = browser.contexts[0].new_page()
        page.set_content(
            "<!doctype html><meta charset=utf-8><label>Probe"
            "<textarea id=probe></textarea></label>"
        )
        field = page.locator("#probe")
        for value in (*UTF8_TEST_VALUES, EXTRA_CHARACTERS):
            field.fill(value)
            actual = field.input_value()
            result = compare_text(value, actual)
            if not result["exact"]:
                raise RuntimeError(f"Browser UTF-8 mismatch: {result['reasons']}")
            checks.append({"value": value, "exact": True})
    finally:
        if page is not None:
            page.close()
        playwright.stop()
    return checks


def validate(cdp_url: str) -> dict:
    for value in (*UTF8_TEST_VALUES, EXTRA_CHARACTERS):
        if corruption_reasons(value, source=True):
            raise RuntimeError(f"Test source unexpectedly flagged: {value!r}")
        if not compare_text(value, value)["exact"]:
            raise RuntimeError(f"In-memory UTF-8 comparison failed: {value!r}")

    known_corruptions = (
        ("Développeur", "D?veloppeur"),
        ("expérience", "expÃ©rience"),
        ("expérience", "exp├®rience"),
    )
    for expected, actual in known_corruptions:
        if compare_text(expected, actual)["exact"]:
            raise RuntimeError(f"Known corruption was not detected: {actual!r}")

    wrapper_value = " | ".join((*UTF8_TEST_VALUES, EXTRA_CHARACTERS))
    wrapper_base64 = base64.b64encode(wrapper_value.encode("utf-8")).decode("ascii")
    wrapper_calls = []

    def fake_cli(arguments):
        wrapper_calls.append(arguments)
        if "fill" in arguments:
            return subprocess.CompletedProcess(arguments, 0, stdout="snapshot", stderr="")
        return subprocess.CompletedProcess(arguments, 0, stdout=wrapper_base64 + "\n", stderr="")

    with tempfile.TemporaryDirectory(prefix="cdi-utf8-") as directory:
        original_cwd = Path.cwd()
        original_run_cli = playwright_utf8._run_cli
        os.chdir(directory)
        try:
            playwright_utf8._run_cli = fake_cli
            wrapper_check = playwright_utf8.fill_text_verified(
                agent="codex",
                session="codex-wttj",
                target="e7",
                value=wrapper_value,
                page_id="utf8-validation",
                label="unicode-probe",
            )
            report = finalize_report(agent="codex", page_id="utf8-validation")
            gate_ok, gate_reason = validate_report_for_state({
                "agent": "codex",
                "page_id": "utf8-validation",
            })
            if not wrapper_check["exact"] or not gate_ok:
                raise RuntimeError(f"Wrapper/gate UTF-8 validation failed: {gate_reason}")
        finally:
            playwright_utf8._run_cli = original_run_cli
            os.chdir(original_cwd)

        pdf = Path(directory) / "unicode.pdf"
        body = "\n\n".join(("Madame, Monsieur,", *UTF8_TEST_VALUES, EXTRA_CHARACTERS))
        _render_pdf(
            body,
            "École d’ingénieur",
            "Développeur – expérience — œuvre",
            "Île-de-France",
            pdf,
        )
        if not pdf.exists() or pdf.stat().st_size <= 1000:
            raise RuntimeError("Unicode PDF generation failed")
        pdf_size = pdf.stat().st_size

    browser_checks = _browser_probe(cdp_url)
    return {
        "status": "passed",
        "encoding": "UTF-8",
        "values": list(UTF8_TEST_VALUES),
        "extra_characters": EXTRA_CHARACTERS,
        "known_corruptions_blocked": [actual for _, actual in known_corruptions],
        "browser_checks": browser_checks,
        "playwright_cli_wrapper": {
            "exact": wrapper_check["exact"],
            "native_fill_argv_preserved": wrapper_calls[0][-1] == wrapper_value,
            "gate": gate_reason,
            "report": str(report),
        },
        "unicode_pdf_bytes": pdf_size,
        "submissions": 0,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="strict")
    os.environ.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    })
    parser = argparse.ArgumentParser()
    parser.add_argument("--cdp-url", default="http://127.0.0.1:9224")
    args = parser.parse_args()
    print(json.dumps(validate(args.cdp_url), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
