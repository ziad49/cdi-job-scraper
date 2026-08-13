import helpers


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
