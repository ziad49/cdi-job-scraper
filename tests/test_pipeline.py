from pathlib import Path
import json
from types import SimpleNamespace

import pipeline
from services.offer_description import DescriptionFetchResult


def test_cmd_ldm_uses_page_description_and_generates_letter(monkeypatch, capsys):
    monkeypatch.setattr(
        pipeline,
        "get_offer_page",
        lambda page_id: {"entreprise": "ACME", "poste": "Data Engineer", "ville": "Paris", "url": "https://example.com"},
    )
    monkeypatch.setattr(
        pipeline,
        "ensure_notion_page_description",
        lambda page_id, **kwargs: DescriptionFetchResult(description="Full description", reason="fetched"),
    )
    called = {}

    def fake_generate(entreprise, poste, ville, description=""):
        called["args"] = (entreprise, poste, ville, description)
        return Path("generated.pdf"), "generated text"

    monkeypatch.setattr(pipeline, "generate_ldm_for_candidature", fake_generate)

    pipeline.cmd_ldm(SimpleNamespace(entreprise="", poste="", ville="", page_id="page-1"))

    out = capsys.readouterr().out
    assert "PDF: generated.pdf" in out
    assert called["args"] == ("ACME", "Data Engineer", "Paris", "Full description")


def test_cmd_ldm_skips_when_offer_is_unavailable(monkeypatch, capsys):
    monkeypatch.setattr(
        pipeline,
        "get_offer_page",
        lambda page_id: {"entreprise": "ACME", "poste": "Data Engineer", "ville": "Paris", "url": "https://example.com"},
    )
    monkeypatch.setattr(
        pipeline,
        "ensure_notion_page_description",
        lambda page_id, **kwargs: DescriptionFetchResult(unavailable=True, reason="http-404"),
    )
    generator_called = {"called": False}

    def fake_generate(*args, **kwargs):
        generator_called["called"] = True
        return Path("generated.pdf"), "generated text"

    monkeypatch.setattr(pipeline, "generate_ldm_for_candidature", fake_generate)

    pipeline.cmd_ldm(SimpleNamespace(entreprise="", poste="", ville="", page_id="page-1"))

    out = capsys.readouterr().out
    assert "SKIP_PLUS_DISPO" in out
    assert generator_called["called"] is False


def test_cmd_claim_can_emit_json(monkeypatch, capsys):
    monkeypatch.setattr(pipeline, "list_offer_locks", lambda: [])
    monkeypatch.setattr(
        pipeline,
        "query_offers_by_status",
        lambda status: [
            {"page_id": "page-1", "entreprise": "ACME", "poste": "Data Engineer", "ville": "Paris", "url": "https://example.com"}
        ],
    )
    monkeypatch.setattr(pipeline, "claim_offer_lock", lambda page_id, agent=None, metadata=None: True)

    pipeline.cmd_claim(SimpleNamespace(agent="codex", limit=10, next=False, json=True,
                                       exclude_page_id=[], exclude_file=""))

    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "CLAIMED"
    assert payload["agent"] == "codex"
    assert payload["page_id"] == "page-1"
    assert payload["sessions"]["wttj"] == "codex-wttj"
    assert payload["sandbox"] == ".playwright-cli-codex"


def test_cmd_claim_skips_excluded_page_ids(monkeypatch, capsys):
    monkeypatch.setattr(pipeline, "list_offer_locks", lambda: [])
    monkeypatch.setattr(
        pipeline,
        "query_offers_by_status",
        lambda status: [
            {"page_id": "skip-me", "entreprise": "Skip", "poste": "One", "ville": "", "url": "https://skip.example"},
            {"page_id": "take-me", "entreprise": "Take", "poste": "Two", "ville": "", "url": "https://take.example"},
        ],
    )
    claimed = []
    monkeypatch.setattr(
        pipeline,
        "claim_offer_lock",
        lambda page_id, agent=None, metadata=None: claimed.append(page_id) or True,
    )

    pipeline.cmd_claim(SimpleNamespace(agent="codex", limit=10, next=False, json=True,
                                       exclude_page_id=["skip-me"], exclude_file=""))

    payload = json.loads(capsys.readouterr().out)
    assert claimed == ["take-me"]
    assert payload["page_id"] == "take-me"
