import requests

from services import notion_client as notion


class FakeResponse:
    def __init__(self, *, json_data=None, status_code=200, text=""):
        self._json_data = json_data or {}
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            error = requests.HTTPError(f"{self.status_code} Client Error")
            error.response = self
            raise error
        return None

    def json(self):
        return self._json_data


def test_update_offer_status_uses_status_payload(monkeypatch):
    captured = {}

    def fake_patch(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return FakeResponse()

    monkeypatch.setattr(notion.requests, "patch", fake_patch)

    assert notion.update_offer_status("page-1", "En attente") is True
    assert captured["json"] == {"properties": {"Statut": {"status": {"name": "En attente"}}}}


def test_get_offer_page_reads_normalized_properties(monkeypatch):
    page_json = {
        "id": "page-1",
        "properties": {
            "Link": {"url": "https://example.com/job"},
            "Entreprise": {"title": [{"plain_text": "ACME"}]},
            "Poste": {"rich_text": [{"plain_text": "Data Engineer"}]},
            "Ville": {"rich_text": [{"plain_text": "Paris"}]},
            "Statut": {"status": {"name": "À postuler"}},
            "Notes": {"rich_text": [{"plain_text": "note"}]},
            "Contact": {"rich_text": [{"plain_text": "hr@example.com"}]},
        },
    }
    monkeypatch.setattr(notion.requests, "get", lambda *args, **kwargs: FakeResponse(json_data=page_json))

    entry = notion.get_offer_page("page-1")

    assert entry == {
        "page_id": "page-1",
        "url": "https://example.com/job",
        "entreprise": "ACME",
        "poste": "Data Engineer",
        "ville": "Paris",
        "statut": "À postuler",
        "notes": "note",
        "contact": "hr@example.com",
    }


def test_append_description_to_page_skips_when_description_exists(monkeypatch):
    monkeypatch.setattr(notion, "_read_page_description", lambda page_id: "Already there")
    patch_mock = monkeypatch.setattr(notion.requests, "patch", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not call")))

    assert notion.append_description_to_page("page-1", "New description") is True


def test_query_offers_without_status_omits_filter(monkeypatch):
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["json"] = json
        return FakeResponse(json_data={"results": [], "has_more": False})

    monkeypatch.setattr(notion.requests, "post", fake_post)

    assert notion.query_offers(None) == []
    assert "filter" not in captured["json"]


def test_read_page_description_paginates(monkeypatch):
    responses = [
        FakeResponse(
            json_data={
                "results": [
                    {
                        "type": "paragraph",
                        "paragraph": {"rich_text": [{"plain_text": "Intro"}]},
                    }
                ],
                "has_more": True,
                "next_cursor": "cursor-1",
            }
        ),
        FakeResponse(
            json_data={
                "results": [
                    {
                        "type": "heading_2",
                        "heading_2": {
                            "rich_text": [{"plain_text": notion.DESCRIPTION_HEADING}]
                        },
                    },
                    {
                        "type": "paragraph",
                        "paragraph": {"rich_text": [{"plain_text": "Body text"}]},
                    },
                ],
                "has_more": False,
            }
        ),
    ]
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append(params)
        return responses[len(calls) - 1]

    monkeypatch.setattr(notion.requests, "get", fake_get)

    assert notion._read_page_description("page-1") == "Body text"
    assert len(calls) == 2
    assert calls[0]["page_size"] == 100
    assert calls[1]["start_cursor"] == "cursor-1"


def test_append_description_to_page_batches_and_recovers(monkeypatch):
    monkeypatch.setattr(notion, "_read_page_description", lambda page_id: "")
    calls = []

    def fake_patch(url, headers=None, json=None, timeout=None):
        batch_size = len(json["children"])
        calls.append(batch_size)
        if batch_size > 1:
            error = requests.HTTPError("400 Client Error")
            error.response = FakeResponse(status_code=400, text="Bad Request")
            raise error
        return FakeResponse()

    monkeypatch.setattr(notion.requests, "patch", fake_patch)

    description = "\n\n".join(f"Paragraph {i}" for i in range(3))

    assert notion.append_description_to_page("page-1", description) is True
    assert calls[0] == 4
    assert 1 in calls


def test_description_to_blocks_respects_utf16_limit():
    blocks = notion._description_to_blocks("a" * 1999 + "😀😀")
    paragraph_texts = [
        block["paragraph"]["rich_text"][0]["text"]["content"]
        for block in blocks
        if block["type"] == "paragraph"
    ]

    assert len(paragraph_texts) == 2
    assert all(len(text.encode("utf-16-le")) // 2 <= 2000 for text in paragraph_texts)
