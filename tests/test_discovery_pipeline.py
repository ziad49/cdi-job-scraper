from models.job_offer import JobOffer
import main
from scrapers import apec, france_travail
from services import gemini_scorer
from utils.result_pool import round_robin_unique


def _offer(title="Développeur Python", source="test", contract="CDI", url="https://example.test/1"):
    return JobOffer(
        titre=title,
        entreprise="Exemple",
        description="Développement d'une application Python, API, SQL, Git et tests automatisés. " * 4,
        ville="Paris - 75",
        url=url,
        type_contrat=contract,
        source=source,
    )


def test_cdi_filter_fails_closed():
    assert main._is_cdi(_offer(contract="CDI"))
    assert main._is_cdi(_offer(contract="Contrat à durée indéterminée"))
    assert not main._is_cdi(_offer(contract="CDD"))
    assert not main._is_cdi(_offer(contract="Alternance"))
    assert not main._is_cdi(_offer(contract=""))


def test_result_cap_is_balanced_across_queries_and_pages():
    buckets = [["a1", "a2", "a3"], ["b1", "b2", "b3"], ["c1", "c2"]]
    assert round_robin_unique(buckets, 6, key=lambda value: value) == [
        "a1", "b1", "c1", "a2", "b2", "c2"
    ]


def test_senior_and_lead_title_filter_variants():
    rejected = (
        "Senior Backend Engineer",
        "Développeur sénior Java",
        "Lead Frontend Developer H/F",
        "Tech Lead Java",
        "Technical Lead",
        "Senior/Lead Developer",
        "Senior & Lead Engineer",
    )
    for title in rejected:
        assert main._has_senior_or_lead_title(_offer(title=title)), title


def test_senior_and_lead_filter_uses_title_only():
    for title in (
        "Développeur Backend",
        "Software Engineer",
        "Expert développement Python",
        "Principal Software Engineer",
        "Staff Engineer",
    ):
        assert not main._has_senior_or_lead_title(_offer(title=title)), title

    offer = _offer(title="Développeur Java")
    offer.description = "Développement Java et travail avec un Tech Lead expérimenté."
    assert not main._has_senior_or_lead_title(offer)


def test_senior_lead_cannot_bypass_central_filter_through_another_source(
    monkeypatch
):
    offers_by_source = {
        "France Travail": [_offer("Senior Backend Engineer", "france_travail")],
        "Apec": [_offer("Développeur sénior Java", "apec")],
        "HelloWork": [_offer("Lead Frontend Developer H/F", "hellowork")],
        "Welcome to the Jungle": [_offer("Tech Lead Java", "wttj")],
    }
    accepted = _offer(
        "Développeur Backend",
        "france_travail",
        url="https://example.test/accepted",
    )
    accepted.description = "Travail avec un Tech Lead. " * 10
    offers_by_source["France Travail"].append(accepted)

    monkeypatch.setattr(
        main,
        "SCRAPERS",
        [
            (name, lambda offers=offers: offers)
            for name, offers in offers_by_source.items()
        ],
    )
    monkeypatch.setattr(main, "DISABLED_SOURCES", {})
    monkeypatch.setattr(main, "filter_offers_by_geo", lambda offers: offers)

    scoring_received = []

    def fake_score(offers, diagnostics=None):
        scoring_received.extend(offers)
        for offer in offers:
            offer.scoring_method = "gemini"
            offer.scoring_status = "accepted"
            offer.pertinent = True
        diagnostics["sent_to_scoring_ids"] = {id(offer) for offer in offers}
        diagnostics["scored_by_gemini_ids"] = {id(offer) for offer in offers}
        diagnostics["scoring_accepted_ids"] = {id(offer) for offer in offers}
        diagnostics["pertinent_ids"] = {id(offer) for offer in offers}
        return offers

    notion_received = []

    def fake_filter_new(offers, urls, combos, diagnostics=None):
        notion_received.extend(offers)
        return offers

    monkeypatch.setattr(main.gemini_scorer, "score_offers", fake_score)
    monkeypatch.setattr(main.gemini_scorer, "audit_duplicates", lambda offers: offers)
    monkeypatch.setattr(main.notion_client, "query_existing_offers", lambda: (set(), set()))
    monkeypatch.setattr(main.notion_client, "filter_new_offers", fake_filter_new)
    monkeypatch.setattr(main.email_sender, "send_digest", lambda *args, **kwargs: None)

    result = main.run(scan_full=True)

    assert scoring_received == [accepted]
    assert notion_received == [accepted]
    for source in offers_by_source:
        assert result["sources"][source]["filter_reasons"].get(
            "senior_or_lead_title", 0
        ) == 1


def test_france_travail_uses_cdi_department_and_page(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

        def json(self):
            return {"resultats": []}

    def fake_get(url, **kwargs):
        captured.update(kwargs)
        return Response()

    monkeypatch.setattr(france_travail.requests, "get", fake_get)
    france_travail._search_offers(
        "token", "développeur Python", start=30, page_size=30, department="92"
    )
    assert ("typeContrat", "CDI") in captured["params"]
    assert ("departement", "92") in captured["params"]
    assert ("range", "30-59") in captured["params"]
    assert not any(key == "natureContrat" for key, _ in captured["params"])


def test_france_travail_accepts_http_206_and_parses_results(monkeypatch):
    expected = {"id": "206-offer", "typeContrat": "CDI"}

    class Response:
        status_code = 206
        headers = {
            "Content-Range": "offres 30-30/31",
            "Accept-Ranges": "offres",
        }
        text = '{"resultats": [{"id": "206-offer"}]}'

        def json(self):
            return {"resultats": [expected]}

    monkeypatch.setattr(france_travail.requests, "get", lambda *args, **kwargs: Response())
    results = france_travail._search_offers(
        "token", "ingénieur développement", start=30, page_size=30
    )

    assert results == [expected]


def test_france_travail_still_rejects_real_http_errors(monkeypatch):
    class Response:
        status_code = 429
        headers = {}
        text = "rate limit"

    monkeypatch.setattr(france_travail.requests, "get", lambda *args, **kwargs: Response())
    try:
        france_travail._search_offers("token", "développeur")
    except RuntimeError as exc:
        assert "HTTP 429" in str(exc)
    else:
        raise AssertionError("HTTP 429 devait rester bloquant")


def test_france_travail_diagnostic_reuses_oauth_and_reports_stages(
    monkeypatch, capsys
):
    offers = [
        _offer(source="france_travail", url="https://example.test/ft-1"),
        _offer(source="france_travail", url="https://example.test/ft-1"),
        _offer(
            source="france_travail",
            contract="CDD",
            url="https://example.test/ft-cdd",
        ),
        _offer(source="france_travail", url="https://example.test/ft-2"),
    ]
    offers[-1].ville = "Lyon - 69"
    captured = {}

    monkeypatch.setattr(france_travail.config, "FRANCE_TRAVAIL_CLIENT_ID", "client-test")
    monkeypatch.setattr(
        france_travail.config, "FRANCE_TRAVAIL_CLIENT_SECRET", "secret-test"
    )
    monkeypatch.setattr(france_travail, "_get_access_token", lambda: "token-test")

    def fake_scrape(*, access_token=None):
        captured["access_token"] = access_token
        return offers

    monkeypatch.setattr(france_travail, "scrape", fake_scrape)
    stats = france_travail.diagnose()

    assert captured["access_token"] == "token-test"
    assert stats == {
        "raw": 4,
        "cdi": 3,
        "non_cdi": 1,
        "after_dedup": 2,
        "after_geo": 1,
    }
    output = capsys.readouterr().out
    assert "Authentification OAuth : OK" in output
    assert "client-test" not in output
    assert "secret-test" not in output


def test_france_travail_diagnostic_redacts_oauth_credentials(monkeypatch, capsys):
    monkeypatch.setattr(france_travail.config, "FRANCE_TRAVAIL_CLIENT_ID", "client-test")
    monkeypatch.setattr(
        france_travail.config, "FRANCE_TRAVAIL_CLIENT_SECRET", "secret-test"
    )

    def fail_auth():
        raise RuntimeError("invalid client-test / secret-test")

    monkeypatch.setattr(france_travail, "_get_access_token", fail_auth)
    try:
        france_travail.diagnose()
    except RuntimeError:
        pass
    else:
        raise AssertionError("diagnose() devait signaler l'échec OAuth")

    output = capsys.readouterr().out
    assert "Authentification OAuth : ERREUR" in output
    assert "client-test" not in output
    assert "secret-test" not in output
    assert "<masqué>" in output


def test_apec_uses_cdi_and_pagination(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

        def json(self):
            return {"resultats": []}

    def fake_post(url, **kwargs):
        captured.update(kwargs)
        return Response()

    monkeypatch.setattr(apec.requests, "post", fake_post)
    apec._search_offers("développeur", page=2, page_size=30)
    payload = captured["json"]
    assert payload["typesContrat"] == []
    assert payload["pagination"] == {"range": 30, "startIndex": 60}


def test_apec_normalizes_verified_search_contract_codes():
    assert apec._extract_contract({"typeContrat": 101888}) == "CDI"
    assert apec._extract_contract({"typeContrat": "101888"}) == "CDI"
    assert apec._extract_contract({"typeContrat": 101887}) == "CDD"
    assert apec._extract_contract({"typeContrat": 101930}) == "Intérim"
    assert apec._extract_contract({"typeContrat": 20053}) == "Alternance"


def test_apec_normalizes_labels_objects_and_lists():
    cases = [
        ({"idNomTypeContrat": "CDI"}, "CDI"),
        ({"typeContrat": {"code": 101888, "libelle": "CDI"}}, "CDI"),
        ({"typeContrat": [{"name": "CDD"}]}, "CDD"),
        ({"typeContrat": "Stage conventionné"}, "Stage"),
        (
            {"typeContrat": "CDD et Alternance - Contrat d'apprentissage"},
            "Contrat d'apprentissage",
        ),
        (
            {"typeContrat": "CDD et Alternance - Contrat de professionnalisation"},
            "Contrat de professionnalisation",
        ),
        ({"contractTypeLabel": "Mission d'intérim"}, "Intérim"),
        ({"contract_type": "Freelance / mission"}, "Freelance"),
    ]
    for raw, expected in cases:
        assert apec._extract_contract(raw) == expected


def test_apec_unknown_contract_fails_closed_and_detail_label_wins():
    assert apec._extract_contract({"typeContrat": 999999}) == "Non précisé"
    assert apec._extract_contract({"typeContrat": "code-inconnu"}) == "Non précisé"
    assert not main._is_cdi(_offer(contract=apec._extract_contract({"typeContrat": 999999})))

    search = {"typeContrat": 101887}
    detail = {"idNomTypeContrat": {"id": 101888, "libelle": "CDI"}}
    assert apec._extract_contract(detail, search) == "CDI"


def test_apec_parser_writes_normalized_contract():
    offer = apec._parse_search_result(
        {
            "numeroOffre": "123456789W",
            "intitule": "Développeur Python F/H",
            "nomCommercial": "Exemple",
            "lieuTexte": "Paris - 75",
            "typeContrat": 101888,
        }
    )
    assert offer is not None
    assert offer.type_contrat == "CDI"
    assert main._is_cdi(offer)


def test_run_reports_each_stage_per_source(monkeypatch):
    a = _offer(source="a", url="https://example.test/a")
    duplicate = _offer(source="a", url="https://example.test/a")
    non_cdi = _offer(source="a", contract="CDD", url="https://example.test/cdd")
    b = _offer(title="Développeur Java", source="b", url="https://example.test/b")

    monkeypatch.setattr(main, "SCRAPERS", [("Source A", lambda: [a, duplicate, non_cdi]), ("Source B", lambda: [b])])
    monkeypatch.setattr(main, "DISABLED_SOURCES", {})
    monkeypatch.setattr(main, "filter_offers_by_geo", lambda offers: offers)

    def fake_score(offers, diagnostics=None):
        a.scoring_method = "gemini"
        a.scoring_status = "accepted"
        a.pertinent = True
        b.scoring_method = "gemini"
        b.scoring_status = "rejected"
        b.pertinent = False
        diagnostics["sent_to_scoring_ids"] = {id(o) for o in offers}
        diagnostics["scored_by_gemini_ids"] = {id(a), id(b)}
        diagnostics["scoring_rejected_ids"] = {id(b)}
        diagnostics["scoring_accepted_ids"] = {id(a)}
        diagnostics["pertinent_ids"] = {id(a)}
        return [a]

    monkeypatch.setattr(main.gemini_scorer, "score_offers", fake_score)
    monkeypatch.setattr(main.gemini_scorer, "audit_duplicates", lambda offers: offers)
    monkeypatch.setattr(main.notion_client, "query_existing_offers", lambda: (set(), set()))
    monkeypatch.setattr(
        main.notion_client,
        "filter_new_offers",
        lambda offers, urls, combos, diagnostics=None: offers,
    )
    monkeypatch.setattr(main.email_sender, "send_digest", lambda *args, **kwargs: None)

    result = main.run(scan_full=True)
    source_a = result["sources"]["Source A"]
    source_b = result["sources"]["Source B"]
    assert source_a["raw"] == 3
    assert source_a["contract_removed"] == 1
    assert source_a["dedup_removed"] == 1
    assert source_a["after_dedup"] == 1
    assert source_a["sent_to_scoring"] == 1
    assert source_a["ready_to_add"] == 1
    assert source_a["added"] == 0  # simulation: no Notion write
    assert source_b["raw"] == 1
    assert source_b["scoring_rejected"] == 1
