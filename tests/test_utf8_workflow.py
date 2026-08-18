import base64
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

import helpers
from services import playwright_utf8
from services import utf8_integrity
from services import ldm_generator


REQUIRED_VALUES = (
    "Développeur",
    "expérience",
    "école d'ingénieur",
    "Île-de-France",
    "43 000 € brut annuel",
)
ALL_REQUIRED_CHARACTERS = "é è ê ë à â ä ù û ü ô ö î ï ç œ É È À Ç ’ ' – —"


@pytest.mark.parametrize("value", REQUIRED_VALUES)
def test_required_values_compare_exactly(value):
    result = utf8_integrity.compare_text(value, value)
    assert result["exact"] is True
    assert result["source_sha256"] == result["actual_sha256"]


@pytest.mark.parametrize(
    ("expected", "actual", "reason"),
    [
        ("Développeur", "D?veloppeur", "unicode-replaced-by-question-mark"),
        ("expérience", "expÃ©rience", "mojibake:'Ã©'"),
        ("expérience", "exp├®rience", "mojibake:'├®'"),
    ],
)
def test_known_corruptions_are_blocked(expected, actual, reason):
    result = utf8_integrity.compare_text(expected, actual)
    assert result["exact"] is False
    assert reason in result["reasons"]


def test_suspicious_corruption_in_source_is_blocked():
    result = utf8_integrity.compare_text("Ing?nieur?e", "Ing?nieur?e")
    assert result["exact"] is False
    assert "question-mark-inside-word" in result["reasons"]


def test_utf8_report_hashes_unicode_and_apply_state_preserves_values(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    page_id = "page-utf8"
    for index, value in enumerate(REQUIRED_VALUES):
        utf8_integrity.record_form_check(
            agent="codex",
            page_id=page_id,
            label=f"field-{index}",
            target=f"e{index}",
            expected=value,
            actual=value,
        )
    utf8_integrity.finalize_report(agent="codex", page_id=page_id)
    helpers.write_apply_state(
        "codex",
        page_id=page_id,
        entreprise="École d’ingénieur",
        poste="Développeur – Île-de-France",
        step="screenshot_taken",
        submit_ready=True,
    )

    raw_report = Path(".apply-state/utf8-codex.json").read_bytes()
    raw_state = Path(".apply-state/session.json").read_bytes()
    assert b"?" not in raw_report
    report = json.loads(raw_report.decode("utf-8", errors="strict"))
    assert report["status"] == "passed"
    assert report["complete"] is True
    assert len(report["checks"]) == len(REQUIRED_VALUES)
    for check, value in zip(report["checks"], REQUIRED_VALUES):
        expected_hash = hashlib.sha256(value.encode("utf-8")).hexdigest()
        assert check["exact"] is True
        assert check["source_contains_unicode"] is True
        assert check["source_sha256"] == expected_hash
        assert check["actual_sha256"] == expected_hash
    state = json.loads(raw_state.decode("utf-8", errors="strict"))
    assert state["entreprise"] == "École d’ingénieur"
    assert state["poste"] == "Développeur – Île-de-France"


def test_submit_ready_is_refused_without_utf8_report(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match="submit_ready refused"):
        helpers.write_apply_state(
            "codex",
            page_id="missing-report",
            step="screenshot_taken",
            submit_ready=True,
        )


def test_playwright_fill_uses_unicode_argv_and_exact_dom_readback(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    value = " | ".join(REQUIRED_VALUES) + " | " + ALL_REQUIRED_CHARACTERS
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    calls = []

    def fake_run(arguments):
        calls.append(arguments)
        if "fill" in arguments:
            return subprocess.CompletedProcess(arguments, 0, stdout="snapshot", stderr="")
        return subprocess.CompletedProcess(arguments, 0, stdout=encoded + "\n", stderr="")

    monkeypatch.setattr(playwright_utf8, "_run_cli", fake_run)
    check = playwright_utf8.fill_text_verified(
        agent="codex",
        session="codex-wttj",
        target="e7",
        value=value,
        page_id="page-browser",
        label="unicode-probe",
    )

    assert check["exact"] is True
    assert calls[0] == ["-s=codex-wttj", "fill", "e7", value]
    assert calls[1][1:3] == ["--raw", "eval"]


def test_playwright_fill_blocks_corrupt_dom_readback(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    actual = "D?veloppeur"
    encoded = base64.b64encode(actual.encode("utf-8")).decode("ascii")

    def fake_run(arguments):
        if "fill" in arguments:
            return subprocess.CompletedProcess(arguments, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(arguments, 0, stdout=encoded, stderr="")

    monkeypatch.setattr(playwright_utf8, "_run_cli", fake_run)
    with pytest.raises(RuntimeError, match="UTF-8 verification blocked submit"):
        playwright_utf8.fill_text_verified(
            agent="codex",
            session="codex-wttj",
            target="e7",
            value="Développeur",
            page_id="page-corrupt",
        )


def test_pdf_renderer_accepts_full_french_unicode(tmp_path):
    output = tmp_path / "unicode.pdf"
    body = "\n\n".join(("Madame, Monsieur,", *REQUIRED_VALUES, ALL_REQUIRED_CHARACTERS))
    result = ldm_generator._render_pdf(
        body,
        "École d’ingénieur",
        "Développeur – expérience — œuvre",
        "Île-de-France",
        output,
    )
    assert result == output
    assert output.exists()
    assert output.stat().st_size > 1000
    assert b"/ToUnicode" in output.read_bytes()


def test_launchers_configure_utf8_process_boundaries():
    root = Path(__file__).resolve().parents[1]
    ps1 = (root / "scripts" / "enable_utf8.ps1").read_text(encoding="utf-8")
    bash = (root / "start_browsers.sh").read_text(encoding="utf-8")
    assert "$global:OutputEncoding = $Utf8NoBom" in ps1
    assert "$env:PYTHONUTF8 = \"1\"" in ps1
    assert "$env:PYTHONIOENCODING = \"utf-8\"" in ps1
    assert "$env:WSLENV" in ps1
    assert "export PYTHONUTF8=1" in bash
    assert "export PYTHONIOENCODING=utf-8" in bash
