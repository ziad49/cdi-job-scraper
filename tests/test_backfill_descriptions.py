from scripts import backfill_descriptions as backfill
from services.offer_description import DescriptionFetchResult


def _offer(url="https://www.welcometothejungle.com/fr/companies/acme/jobs/x", page_id="page-1"):
    return {
        "entreprise": "ACME",
        "poste": "Data Engineer",
        "url": url,
        "page_id": page_id,
    }


def test_filter_offers_skips_aggregators_and_applies_domain_filter():
    offers = [
        _offer(url="https://www.welcometothejungle.com/fr/companies/acme/jobs/x"),
        _offer(url="https://www.indeed.com/viewjob?jk=123", page_id="page-2"),
        _offer(url="https://jobs.example.com/x", page_id="page-3"),
    ]

    filtered = backfill.filter_offers(offers, domain_filters=["welcometothejungle.com"])

    assert filtered == [offers[0]]


def test_backfill_offers_writes_description_in_dry_run(monkeypatch):
    offer = _offer()
    monkeypatch.setattr(backfill, "_read_page_description", lambda page_id: "")
    monkeypatch.setattr(
        backfill,
        "fetch_offer_description_result",
        lambda url, title="", company="": DescriptionFetchResult(description="Full description", reason="fetched"),
    )
    append_mock = {"called": False}
    update_mock = {"called": False}

    def fake_append(*args, **kwargs):
        append_mock["called"] = True
        return True

    def fake_update(*args, **kwargs):
        update_mock["called"] = True
        return True

    monkeypatch.setattr(backfill, "append_description_to_page", fake_append)
    monkeypatch.setattr(backfill, "update_offer_status", fake_update)
    monkeypatch.setattr(backfill.time, "sleep", lambda *_: None)

    backfilled, skipped, failed, blocked = backfill.backfill_offers(
        [offer],
        dry_run=True,
        mark_unavailable=True,
        rate_limit_seconds=0,
    )

    assert (backfilled, skipped, failed, blocked) == (1, 0, 0, 0)
    assert append_mock["called"] is False
    assert update_mock["called"] is False


def test_backfill_offers_marks_unavailable_when_requested(monkeypatch):
    offer = _offer()
    monkeypatch.setattr(backfill, "_read_page_description", lambda page_id: "")
    monkeypatch.setattr(
        backfill,
        "fetch_offer_description_result",
        lambda url, title="", company="": DescriptionFetchResult(unavailable=True, reason="http-404"),
    )
    captured = {}

    def fake_update(page_id, status):
        captured["page_id"] = page_id
        captured["status"] = status
        return True

    monkeypatch.setattr(backfill, "update_offer_status", fake_update)
    monkeypatch.setattr(backfill.time, "sleep", lambda *_: None)

    backfilled, skipped, failed, blocked = backfill.backfill_offers(
        [offer],
        dry_run=False,
        mark_unavailable=True,
        rate_limit_seconds=0,
    )

    assert (backfilled, skipped, failed, blocked) == (0, 0, 1, 0)
    assert captured == {"page_id": "page-1", "status": "Plus dispo"}


def test_backfill_offers_skips_existing_description(monkeypatch):
    offer = _offer()
    monkeypatch.setattr(backfill, "_read_page_description", lambda page_id: "Already present")
    fetch_mock_called = {"called": False}

    def fake_fetch(*args, **kwargs):
        fetch_mock_called["called"] = True
        return DescriptionFetchResult(description="Should not be used")

    monkeypatch.setattr(backfill, "fetch_offer_description_result", fake_fetch)
    monkeypatch.setattr(backfill.time, "sleep", lambda *_: None)

    backfilled, skipped, failed, blocked = backfill.backfill_offers(
        [offer],
        dry_run=False,
        mark_unavailable=False,
        rate_limit_seconds=0,
    )

    assert (backfilled, skipped, failed, blocked) == (0, 1, 0, 0)
    assert fetch_mock_called["called"] is False


def test_backfill_offers_skips_locked_pages(monkeypatch):
    offer = _offer()
    monkeypatch.setattr(backfill, "is_offer_locked", lambda page_id: True)
    monkeypatch.setattr(backfill, "_read_page_description", lambda page_id: (_ for _ in ()).throw(AssertionError("should not read")))
    monkeypatch.setattr(backfill, "fetch_offer_description_result", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not fetch")))
    monkeypatch.setattr(backfill.time, "sleep", lambda *_: None)

    backfilled, skipped, failed, blocked = backfill.backfill_offers(
        [offer],
        dry_run=False,
        mark_unavailable=False,
        rate_limit_seconds=0,
    )

    assert (backfilled, skipped, failed, blocked) == (0, 1, 0, 0)


def test_backfill_offers_counts_blocked_items(monkeypatch):
    offer = _offer()
    monkeypatch.setattr(backfill, "_read_page_description", lambda page_id: "")
    monkeypatch.setattr(
        backfill,
        "fetch_offer_description_result",
        lambda url, title="", company="": DescriptionFetchResult(blocked=True, reason="blocked-http-403"),
    )
    monkeypatch.setattr(backfill.time, "sleep", lambda *_: None)

    backfilled, skipped, failed, blocked = backfill.backfill_offers(
        [offer],
        dry_run=False,
        mark_unavailable=False,
        rate_limit_seconds=0,
    )

    assert (backfilled, skipped, failed, blocked) == (0, 0, 0, 1)
