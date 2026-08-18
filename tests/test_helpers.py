import helpers
import config


def test_set_notion_status_uses_select_payload(monkeypatch):
    captured = {}

    def fake_patch(url, headers=None, json=None):
        captured["url"] = url
        captured["json"] = json

        class Response:
            def raise_for_status(self):
                return None

        return Response()

    monkeypatch.setattr("requests.patch", fake_patch)

    helpers.set_notion_status("page-1", "En attente")

    assert captured["json"] == {"properties": {"Statut": {"select": {"name": "En attente"}}}}


def test_copy_files_removes_only_stale_cv_and_copies_configured_one(
    monkeypatch, tmp_path
):
    project = tmp_path / "project"
    sandbox = project / ".playwright-cli-codex"
    sandbox.mkdir(parents=True)
    source = tmp_path / "Current Candidate_CV.pdf"
    source.write_bytes(b"new-cv")

    old_named_candidate = sandbox / "Current Candidate.pdf"
    old_generic_cv = sandbox / "CV_old.pdf"
    ldm = sandbox / "LDM_Current_Candidate.pdf"
    portfolio = sandbox / "Portfolio.pdf"
    old_named_candidate.write_bytes(b"old")
    old_generic_cv.write_bytes(b"old")
    ldm.write_bytes(b"ldm")
    portfolio.write_bytes(b"portfolio")

    monkeypatch.setattr(helpers, "PROJECT_ROOT", project)
    monkeypatch.setattr(helpers, "get_playwright_sandbox", lambda agent=None: str(sandbox))
    monkeypatch.setattr(config, "CANDIDATE_CV_PATH", source)
    monkeypatch.setattr(config, "CANDIDATE_FULL_NAME", "Current Candidate")
    monkeypatch.setattr(config, "CANDIDATE_PLAQUETTE_PATH", None)
    monkeypatch.setattr(config, "CANDIDATE_LETTRES_DIR", None)

    helpers.copy_files_to_sandbox("ACME", "codex")

    assert not old_named_candidate.exists()
    assert not old_generic_cv.exists()
    assert (sandbox / source.name).read_bytes() == b"new-cv"
    assert ldm.read_bytes() == b"ldm"
    assert portfolio.read_bytes() == b"portfolio"


def test_cleanup_never_deletes_configured_source(monkeypatch, tmp_path):
    project = tmp_path / "project"
    sandbox = project / ".playwright-cli-codex"
    sandbox.mkdir(parents=True)
    source = tmp_path / "Candidate_CV.pdf"
    source.write_bytes(b"source")
    (sandbox / "Candidate.pdf").write_bytes(b"old")
    monkeypatch.setattr(helpers, "PROJECT_ROOT", project)

    helpers.cleanup_stale_cv_copies(sandbox, source, "Candidate")

    assert source.read_bytes() == b"source"
