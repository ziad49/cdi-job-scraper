import json

import main
from models.job_offer import JobOffer
from services import gemini_scorer


def _offer(index=0, source="test"):
    return JobOffer(
        titre=f"Développeur Python {index}",
        entreprise=f"Entreprise {index}",
        description=("Développement Python, API, SQL, Git et tests automatisés. " * 8),
        ville="Paris - 75",
        url=f"https://example.test/{index}",
        type_contrat="CDI",
        source=source,
    )


def _payload(count, score=70):
    return json.dumps(
        [
            {
                "id": index,
                "score": score,
                "decision": score >= gemini_scorer.config.SCORE_THRESHOLD,
                "justification": f"Justification {index}",
            }
            for index in range(count)
        ],
        ensure_ascii=False,
    )


def _disable_secondary_llms(monkeypatch):
    monkeypatch.setattr(gemini_scorer.config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(gemini_scorer.config, "GROQ_API_KEY", "")


def test_valid_gemini_batch_is_applied_atomically(monkeypatch):
    offers = [_offer(1), _offer(2)]
    captured = {}

    def fake_call(model, prompt, max_tokens=500, *, structured=False):
        captured["structured"] = structured
        return _payload(2)

    monkeypatch.setattr(gemini_scorer, "_call_gemini_once", fake_call)
    gemini_scorer._score_batch_once(list(enumerate(offers)), object())

    assert captured["structured"] is True
    assert [offer.scoring_method for offer in offers] == ["gemini", "gemini"]
    assert all(offer.scoring_status == "accepted" for offer in offers)


def test_truncated_gemini_json_is_rejected():
    try:
        gemini_scorer._parse_complete_batch('[{"id": 0, "score": 70', 1)
    except gemini_scorer.GeminiBatchValidationError as exc:
        assert "tronqué" in str(exc)
    else:
        raise AssertionError("Le JSON tronqué aurait dû être rejeté")


def test_incomplete_gemini_batch_is_rejected():
    try:
        gemini_scorer._parse_complete_batch(_payload(1), 2)
    except gemini_scorer.GeminiBatchValidationError as exc:
        assert "incomplet" in str(exc)
    else:
        raise AssertionError("Le batch incomplet aurait dû être rejeté")


def test_invalid_batch_retry_then_success(monkeypatch):
    offers = [_offer(1), _offer(2)]
    calls = []

    def fake_once(batch, model):
        calls.append(len(batch))
        if len(calls) == 1:
            raise gemini_scorer.GeminiBatchValidationError("tronqué")
        for _, offer in batch:
            gemini_scorer._apply_llm_result(
                offer,
                {"score": 70, "decision": True, "justification": "OK"},
                "gemini",
            )

    monkeypatch.setattr(gemini_scorer, "_score_batch_once", fake_once)
    gemini_scorer._gemini_dead_for_session = False
    gemini_scorer._score_batch_resilient(list(enumerate(offers)), object())

    assert calls == [2, 2]
    assert all(offer.scoring_method == "gemini" for offer in offers)


def test_failed_batch_is_split_but_never_scored_individually(monkeypatch):
    offers = [_offer(index) for index in range(4)]
    calls = []

    def fake_once(batch, model):
        calls.append(len(batch))
        if len(batch) == 4:
            raise gemini_scorer.GeminiBatchValidationError("incomplet")
        for _, offer in batch:
            gemini_scorer._apply_llm_result(
                offer,
                {"score": 70, "decision": True, "justification": "OK"},
                "gemini",
            )

    monkeypatch.setattr(gemini_scorer, "_score_batch_once", fake_once)
    gemini_scorer._gemini_dead_for_session = False
    gemini_scorer._score_batch_resilient(list(enumerate(offers)), object())

    assert calls == [4, 4, 2, 2]
    assert 1 not in calls
    assert all(offer.scoring_method == "gemini" for offer in offers)


def test_normal_batching_avoids_single_offer_remainder():
    offers = [_offer(index) for index in range(gemini_scorer.BATCH_SIZE + 1)]
    sizes = [len(batch) for batch in gemini_scorer._iter_gemini_batches(offers)]
    assert sizes == [gemini_scorer.BATCH_SIZE - 1, 2]


def test_quota_429_stops_all_further_gemini_calls(monkeypatch):
    class Models:
        def __init__(self):
            self.calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            raise RuntimeError("429 RESOURCE_EXHAUSTED quota exhausted")

    class Client:
        def __init__(self):
            self.models = Models()

    client = Client()
    gemini_scorer._gemini_dead_for_session = False
    gemini_scorer._gemini_unavailable_reason = None

    for _ in range(2):
        try:
            gemini_scorer._call_gemini_once(client, "prompt")
        except gemini_scorer.GeminiQuotaError:
            pass

    assert client.models.calls == 1
    assert gemini_scorer._gemini_dead_for_session is True


def test_no_secondary_llm_produces_unscored_heuristic(monkeypatch):
    _disable_secondary_llms(monkeypatch)
    offer = _offer()
    gemini_scorer._score_with_secondary_or_heuristic(offer)

    assert offer.scoring_method == "heuristic"
    assert offer.scoring_status == "unscored"
    assert offer.pertinent is False


def test_heuristic_offer_cannot_be_returned_for_notion(monkeypatch):
    _disable_secondary_llms(monkeypatch)
    monkeypatch.setattr(
        gemini_scorer,
        "_init_model",
        lambda: (_ for _ in ()).throw(RuntimeError("Gemini absent")),
    )
    offer = _offer()
    diagnostics = {}

    accepted = gemini_scorer.score_offers([offer], diagnostics=diagnostics)

    assert offer.score_gemini >= gemini_scorer.config.SCORE_THRESHOLD
    assert accepted == []
    assert diagnostics["scored_by_heuristic_ids"] == {id(offer)}
    assert diagnostics["unscored_ids"] == {id(offer)}
    assert diagnostics["scoring_accepted_ids"] == set()


def test_scoring_method_and_method_summary_reach_main_without_notion_write(monkeypatch):
    accepted, rejected, unscored = [_offer(i, "test_source") for i in range(3)]
    monkeypatch.setattr(main, "SCRAPERS", [("Test", lambda: [accepted, rejected, unscored])])
    monkeypatch.setattr(main, "DISABLED_SOURCES", {})
    monkeypatch.setattr(main, "filter_offers_by_geo", lambda offers: offers)

    def fake_score(offers, diagnostics=None):
        accepted.scoring_method = "gemini"
        accepted.scoring_status = "accepted"
        accepted.pertinent = True
        rejected.scoring_method = "groq"
        rejected.scoring_status = "rejected"
        rejected.pertinent = False
        unscored.scoring_method = "heuristic"
        unscored.scoring_status = "unscored"
        unscored.pertinent = False
        diagnostics.update(
            sent_to_scoring_ids={id(o) for o in offers},
            scored_by_gemini_ids={id(accepted)},
            scored_by_secondary_llm_ids={id(rejected)},
            scored_by_heuristic_ids={id(unscored)},
            unscored_ids={id(unscored)},
            scoring_rejected_ids={id(rejected)},
            scoring_accepted_ids={id(accepted)},
            pertinent_ids={id(accepted)},
            unscored_offers=[{"titre": unscored.titre}],
        )
        # Simulate a future scorer regression returning an heuristic offer: the
        # main pipeline must still keep it away from Notion.
        return [accepted, unscored]

    notion_seen = []
    monkeypatch.setattr(main.gemini_scorer, "score_offers", fake_score)
    monkeypatch.setattr(main.gemini_scorer, "audit_duplicates", lambda offers: offers)
    monkeypatch.setattr(main.notion_client, "query_existing_offers", lambda: (set(), set()))
    monkeypatch.setattr(
        main.notion_client,
        "filter_new_offers",
        lambda offers, *args, **kwargs: notion_seen.extend(offers) or offers,
    )
    monkeypatch.setattr(
        main.notion_client,
        "insert_offers",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("écriture Notion interdite")),
    )
    monkeypatch.setattr(main.email_sender, "send_digest", lambda *args, **kwargs: None)

    result = main.run(scan_full=True)

    assert notion_seen == [accepted]
    assert result["scoring"] == {
        "sent_to_scoring": 3,
        "scored_by_gemini": 1,
        "scored_by_secondary_llm": 1,
        "scored_by_heuristic": 1,
        "unscored": 1,
        "scoring_rejected": 1,
        "scoring_accepted": 1,
    }
    assert result["unscored_offers"] == [{"titre": unscored.titre}]
