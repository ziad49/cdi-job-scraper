"""Multi-source CDI job discovery pipeline with per-source diagnostics."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

import config
from models.job_offer import JobOffer
from scrapers import apec, france_travail, hellowork, wttj
from services import availability_checker, email_sender, gemini_scorer, notion_client
from services.geo_filter import filter_offers_by_geo
from utils.deduplicator import deduplicate_offers
from utils.logger import get_logger
from utils.string_utils import normalize_text

log = get_logger(__name__)


# Sources that can currently prove a CDI contract and return usable records.
SCRAPERS = [
    ("France Travail", france_travail.scrape),
    ("Welcome to the Jungle", wttj.scrape),
    ("HelloWork", hellowork.scrape),
    ("Apec", apec.scrape),
]

# Keep disabled sources visible in every diagnostic instead of silently removing
# them from the configured universe.
DISABLED_SOURCES = {
    "La Bonne Alternance": "non applicable: source exclusivement alternance, incompatible avec CDI uniquement",
    "Indeed": "désactivée: le scraper ne vérifie pas le contrat et étiquetait arbitrairement chaque résultat CDI",
    "RegionsJob": "désactivée: ancien domaine du groupe HelloWork, résultats redirigés/dupliqués et parseur non fiable",
    "LesJeudis": "désactivée: protection anti-bot, scraper HTTP non opérationnel",
    "WeLoveDevs": "désactivée: endpoint Algolia non valide",
    "JobTeaser": "désactivée: HTTP 403 anti-bot",
}


def _blank_source_stats(status: str = "enabled", reason: str = "") -> dict:
    return {
        "status": status,
        "reason": reason,
        "raw": 0,
        "contract_removed": 0,
        "after_dedup": 0,
        "dedup_removed": 0,
        "geo_removed": 0,
        "prefilter_removed": 0,
        "filter_reasons": {},
        "sent_to_scoring": 0,
        "scored_by_gemini": 0,
        "scored_by_secondary_llm": 0,
        "scored_by_heuristic": 0,
        "unscored": 0,
        "scoring_rejected": 0,
        "scoring_accepted": 0,
        "semantic_dedup_removed": 0,
        "notion_existing": 0,
        "local_already_applied": 0,
        "ready_to_add": 0,
        "added": 0,
        "insert_failed": 0,
        "errors": [],
    }


def _source_name(offer: JobOffer) -> str:
    return getattr(offer, "_pipeline_source_name", None) or offer.source or "Unknown"


def _mark_count(stats: dict[str, dict], offers: list[JobOffer], field: str) -> None:
    for offer in offers:
        stats[_source_name(offer)][field] += 1


def _is_cdi(offer: JobOffer) -> bool:
    contract = normalize_text(str(offer.type_contrat or "")).lower()
    return any(token in contract for token in ("cdi", "duree indeterminee", "permanent"))


_SENIOR_OR_LEAD_TITLE_RE = re.compile(r"\b(?:senior|lead)\b", re.IGNORECASE)
_INSERTABLE_SCORING_METHODS = {"gemini", "claude", "groq"}


def _has_senior_or_lead_title(offer: JobOffer) -> bool:
    """Reject Senior/Lead only when it appears as a title word."""
    title = normalize_text(str(offer.titre or ""))
    return bool(_SENIOR_OR_LEAD_TITLE_RE.search(title))


def _scrape_one(name: str, fn) -> tuple[str, list[JobOffer], str | None]:
    try:
        offers = fn()
        if not isinstance(offers, list):
            raise TypeError(f"retour invalide: {type(offers).__name__}, list attendue")
        for offer in offers:
            setattr(offer, "_pipeline_source_name", name)
        return name, offers, None
    except Exception as exc:
        return name, [], f"{type(exc).__name__}: {exc}"


def check_env() -> list[str]:
    """Return actionable configuration warnings without hiding source failures."""
    warnings = []
    if not config.FRANCE_TRAVAIL_CLIENT_ID or not config.FRANCE_TRAVAIL_CLIENT_SECRET:
        warnings.append("France Travail: identifiants OAuth absents")
    if not config.NOTION_API_KEY or not config.NOTION_DATABASE_ID:
        warnings.append("Notion: NOTION_API_KEY / NOTION_DATABASE_ID absents")
    if not (
        config.GEMINI_API_KEY
        or config.GCP_PROJECT_ID
        or config.ANTHROPIC_API_KEY
        or config.GROQ_API_KEY
    ):
        warnings.append(
            "Scoring: aucun fournisseur LLM configuré; les offres resteront non scorées "
            "et l'heuristique sera uniquement diagnostique"
        )
    for warning in warnings:
        log.warning(warning)
    return warnings


def _log_source_summary(source_stats: dict[str, dict]) -> None:
    log.info("\n" + "=" * 120)
    log.info("DIAGNOSTIC PAR SOURCE")
    log.info("=" * 120)
    for source, s in source_stats.items():
        filtered = s["raw"] - s["contract_removed"] - s["dedup_removed"] - s["geo_removed"] - s["prefilter_removed"]
        log.info(
            f"{source:<23} brut: {s['raw']:>4} | après dédup: {s['after_dedup']:>4} | "
            f"filtré: {max(0, filtered):>4} | scoring: {s['sent_to_scoring']:>4} | "
            f"acceptées: {s['scoring_accepted']:>4} | rejet score: {s['scoring_rejected']:>4} | "
            f"non scorées: {s['unscored']:>4} | Notion: {s['notion_existing']:>3} | "
            f"ajouté: {s['added']:>3}"
        )
        if s["sent_to_scoring"]:
            log.info(
                f"  méthodes: Gemini={s['scored_by_gemini']} | "
                f"LLM secondaire={s['scored_by_secondary_llm']} | "
                f"heuristique diagnostic={s['scored_by_heuristic']}"
            )
        reasons = []
        if s["contract_removed"]:
            reasons.append(f"non-CDI={s['contract_removed']}")
        if s["dedup_removed"]:
            reasons.append(f"doublons={s['dedup_removed']}")
        if s["geo_removed"]:
            reasons.append(f"hors-zone={s['geo_removed']}")
        reasons.extend(f"{key}={value}" for key, value in sorted(s["filter_reasons"].items()))
        if s["semantic_dedup_removed"]:
            reasons.append(f"doublons-sémantiques={s['semantic_dedup_removed']}")
        if s["local_already_applied"]:
            reasons.append(f"déjà-postulées-local={s['local_already_applied']}")
        if s["insert_failed"]:
            reasons.append(f"échecs-insertion={s['insert_failed']}")
        if reasons:
            log.info(f"  filtres: {' | '.join(reasons)}")
        if s["status"] != "enabled" or s["reason"]:
            log.info(f"  statut: {s['status']} — {s['reason']}")
        for error in s["errors"]:
            log.info(f"  erreur: {error}")
    log.info("=" * 120)


def run(dry_run: bool = False, scan_full: bool = False) -> dict:
    """Scrape -> CDI -> dedupe -> geo -> score -> Notion, with full attribution."""
    do_scoring = scan_full or not dry_run
    do_notion_check = scan_full or not dry_run
    is_simulation = dry_run or scan_full
    started = time.time()

    log.info("=" * 60)
    log.info("Job Scraper CDI développement logiciel - Démarrage")
    log.info(f"Mode: {'SIMULATION' if is_simulation else 'PRODUCTION'}")
    env_warnings = check_env()

    source_stats = {name: _blank_source_stats() for name, _ in SCRAPERS}
    source_stats.update(
        {
            name: _blank_source_stats("disabled", reason)
            for name, reason in DISABLED_SOURCES.items()
        }
    )
    all_offers: list[JobOffer] = []
    scrape_errors: list[str] = []

    with ThreadPoolExecutor(max_workers=len(SCRAPERS)) as executor:
        futures = {executor.submit(_scrape_one, name, fn): name for name, fn in SCRAPERS}
        for future in as_completed(futures):
            name, offers, error = future.result()
            source_stats[name]["raw"] = len(offers)
            if error:
                source_stats[name]["status"] = "error"
                source_stats[name]["errors"].append(error)
                scrape_errors.append(f"{name}: {error}")
                log.error(f"[FAIL] {name}: {error}")
            else:
                all_offers.extend(offers)
                log.info(f"[OK] {name}: {len(offers)} offres brutes")

    # Fail closed on contract type. Sources may optimize upstream, this remains
    # the final guarantee that only CDI enter the matching pipeline.
    cdi_offers = []
    for offer in all_offers:
        if _is_cdi(offer):
            cdi_offers.append(offer)
        else:
            source_stats[_source_name(offer)]["contract_removed"] += 1

    # Central title pre-filter: it runs for every source before deduplication,
    # geography, Gemini and Notion. Descriptions are deliberately ignored.
    title_eligible_offers = []
    for offer in cdi_offers:
        if _has_senior_or_lead_title(offer):
            source = _source_name(offer)
            source_stats[source]["prefilter_removed"] += 1
            counter = Counter(source_stats[source]["filter_reasons"])
            counter["senior_or_lead_title"] += 1
            source_stats[source]["filter_reasons"] = dict(counter)
        else:
            title_eligible_offers.append(offer)

    dedup_diag: dict = {}
    unique_offers = deduplicate_offers(title_eligible_offers, diagnostics=dedup_diag)
    removed_ids = dedup_diag.get("removed_offer_ids", set())
    for offer in title_eligible_offers:
        if id(offer) in removed_ids:
            source_stats[_source_name(offer)]["dedup_removed"] += 1
    _mark_count(source_stats, unique_offers, "after_dedup")

    geo_offers = filter_offers_by_geo(unique_offers)
    geo_ids = {id(o) for o in geo_offers}
    for offer in unique_offers:
        if id(offer) not in geo_ids:
            source_stats[_source_name(offer)]["geo_removed"] += 1

    scoring_diag: dict = {}
    if do_scoring:
        scoring_candidates = gemini_scorer.score_offers(geo_offers, diagnostics=scoring_diag)
        # Defense in depth: Notion can only receive an offer explicitly accepted
        # by a successful LLM. A heuristic score is never insertion authority.
        pertinent_offers = [
            offer
            for offer in scoring_candidates
            if offer.scoring_method in _INSERTABLE_SCORING_METHODS
            and offer.scoring_status == "accepted"
            and offer.pertinent is True
        ]
        pertinent_candidate_ids = {id(offer) for offer in pertinent_offers}
        blocked_candidates = [
            offer for offer in scoring_candidates if id(offer) not in pertinent_candidate_ids
        ]
        if blocked_candidates:
            log.error(
                f"Barrière fail-closed: {len(blocked_candidates)} résultat(s) non LLM/accepté(s) "
                "écarté(s) avant Notion."
            )
        sent_ids = scoring_diag.get("sent_to_scoring_ids", set())
        gemini_ids = scoring_diag.get("scored_by_gemini_ids", set())
        secondary_ids = scoring_diag.get("scored_by_secondary_llm_ids", set())
        heuristic_ids = scoring_diag.get("scored_by_heuristic_ids", set())
        unscored_ids = scoring_diag.get("unscored_ids", set())
        rejected_ids = scoring_diag.get("scoring_rejected_ids", set())
        accepted_ids = scoring_diag.get("scoring_accepted_ids", set())
        prefilters = scoring_diag.get("prefilter_by_offer", {})
        for offer in geo_offers:
            source = _source_name(offer)
            if id(offer) in sent_ids:
                source_stats[source]["sent_to_scoring"] += 1
            if id(offer) in gemini_ids:
                source_stats[source]["scored_by_gemini"] += 1
            if id(offer) in secondary_ids:
                source_stats[source]["scored_by_secondary_llm"] += 1
            if id(offer) in heuristic_ids:
                source_stats[source]["scored_by_heuristic"] += 1
            if id(offer) in unscored_ids:
                source_stats[source]["unscored"] += 1
            if id(offer) in rejected_ids:
                source_stats[source]["scoring_rejected"] += 1
            if id(offer) in accepted_ids:
                source_stats[source]["scoring_accepted"] += 1
            reason = prefilters.get(id(offer))
            if reason:
                source_stats[source]["prefilter_removed"] += 1
                counter = Counter(source_stats[source]["filter_reasons"])
                counter[reason] += 1
                source_stats[source]["filter_reasons"] = dict(counter)
    else:
        log.info("SKIP: scoring (dry-run rapide)")
        pertinent_offers = geo_offers

    before_semantic = {id(o): o for o in pertinent_offers}
    if do_scoring and len(pertinent_offers) > 1:
        pertinent_offers = gemini_scorer.audit_duplicates(pertinent_offers)
    after_semantic_ids = {id(o) for o in pertinent_offers}
    for offer_id, offer in before_semantic.items():
        if offer_id not in after_semantic_ids:
            source_stats[_source_name(offer)]["semantic_dedup_removed"] += 1

    notion_diag: dict = {}
    if do_notion_check and pertinent_offers:
        try:
            existing_urls, existing_combos = notion_client.query_existing_offers()
            new_offers = notion_client.filter_new_offers(
                pertinent_offers,
                existing_urls,
                existing_combos,
                diagnostics=notion_diag,
            )
        except Exception as exc:
            # A failed duplicate check must never risk inserting duplicates.
            error = f"Notion duplicate check: {type(exc).__name__}: {exc}"
            scrape_errors.append(error)
            log.error(error)
            new_offers = []
    else:
        new_offers = pertinent_offers

    reason_by_offer = notion_diag.get("reason_by_offer", {})
    for offer in pertinent_offers:
        reason = reason_by_offer.get(id(offer), "")
        if reason.startswith("notion_"):
            source_stats[_source_name(offer)]["notion_existing"] += 1
        elif reason.startswith("local_"):
            source_stats[_source_name(offer)]["local_already_applied"] += 1
    _mark_count(source_stats, new_offers, "ready_to_add")

    inserted = 0
    if new_offers and is_simulation:
        log.info(f"DRY RUN: {len(new_offers)} offres seraient ajoutées; aucune écriture Notion")
    elif new_offers:
        insert_diag: dict = {}
        inserted = notion_client.insert_offers(new_offers, diagnostics=insert_diag)
        inserted_ids = insert_diag.get("inserted_offer_ids", set())
        failed_ids = insert_diag.get("failed_offer_ids", set())
        for offer in new_offers:
            source = _source_name(offer)
            if id(offer) in inserted_ids:
                source_stats[source]["added"] += 1
            elif id(offer) in failed_ids:
                source_stats[source]["insert_failed"] += 1

    availability_stats = {"checked": 0, "unavailable": 0, "updated": 0}
    if not is_simulation:
        try:
            availability_stats = availability_checker.check_offers_availability()
        except Exception as exc:
            log.error(f"Vérification disponibilité: {exc}")

    elapsed = time.time() - started
    scoring_totals = {
        key: sum(values[key] for values in source_stats.values())
        for key in (
            "sent_to_scoring",
            "scored_by_gemini",
            "scored_by_secondary_llm",
            "scored_by_heuristic",
            "unscored",
            "scoring_rejected",
            "scoring_accepted",
        )
    }
    result = {
        "sources": source_stats,
        "scoring": scoring_totals,
        "unscored_offers": scoring_diag.get("unscored_offers", []),
        "totals": {
            "raw": len(all_offers),
            "cdi": len(cdi_offers),
            "after_dedup": len(unique_offers),
            "after_geo": len(geo_offers),
            "pertinent": len(pertinent_offers),
            "ready_to_add": len(new_offers),
            "added": inserted,
        },
        # Backward-compatible aggregate keys used by the digest/dashboard.
        "unique_offers": len(unique_offers),
        "pertinent_offers": len(pertinent_offers),
        "new_offers": len(new_offers),
        "inserted_notion": inserted,
        "elapsed_seconds": round(elapsed, 1),
        "availability": availability_stats,
        "environment_warnings": env_warnings,
        "errors": scrape_errors,
    }

    _log_source_summary(source_stats)
    log.info(
        "Scoring total:\n"
        f"Gemini: {scoring_totals['scored_by_gemini']}\n"
        f"LLM secondaire: {scoring_totals['scored_by_secondary_llm']}\n"
        f"Heuristique diagnostic: {scoring_totals['scored_by_heuristic']}\n"
        f"Non scorées: {scoring_totals['unscored']}\n"
        f"Acceptées: {scoring_totals['scoring_accepted']}\n"
        f"Rejetées: {scoring_totals['scoring_rejected']}"
    )
    log.info(
        f"TOTAL brut={len(all_offers)} | CDI={len(cdi_offers)} | dédup={len(unique_offers)} | "
        f"zone={len(geo_offers)} | pertinents={len(pertinent_offers)} | "
        f"prêts={len(new_offers)} | ajoutés={inserted} | durée={elapsed:.1f}s"
    )
    try:
        digest_result = dict(result)
        digest_result["sources"] = {
            name: values["raw"] for name, values in source_stats.items()
        }
        email_sender.send_digest(digest_result, dry_run=is_simulation)
    except Exception as exc:
        log.warning(f"Digest non envoyé: {exc}")
    return result


def main(request=None):
    dry_run = False
    scan_full = False
    if request:
        body = request.get_json(silent=True) or {}
        dry_run = bool(body.get("dry_run", False))
        scan_full = bool(body.get("dry_run_full", False) or body.get("dry_run_scorer", False))
        dry_run = dry_run or request.args.get("dry_run", "").lower() in ("true", "1")
        scan_full = scan_full or request.args.get("dry_run_scorer", "").lower() in ("true", "1")
        scan_full = scan_full or request.args.get("dry_run_full", "").lower() in ("true", "1")
    result = run(dry_run=dry_run, scan_full=scan_full)
    return json.dumps(result, ensure_ascii=False), 200, {"Content-Type": "application/json"}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Job Scraper CDI développement logiciel")
    parser.add_argument("--dry-run", action="store_true", help="Sans scoring, Notion ni écriture")
    parser.add_argument(
        "--dry-run-scorer",
        action="store_true",
        help="Simulation complète avec scoring et déduplication Notion, sans écriture",
    )
    parser.add_argument("--source", type=str, help="Tester une source isolée")
    parser.add_argument("--check-availability", action="store_true")
    args = parser.parse_args()

    if args.check_availability:
        print(json.dumps(availability_checker.check_offers_availability(), indent=2, ensure_ascii=False))
        raise SystemExit(0)

    if args.source:
        source_map = {
            "france_travail": ("France Travail", france_travail.scrape),
            "wttj": ("Welcome to the Jungle", wttj.scrape),
            "hellowork": ("HelloWork", hellowork.scrape),
            "apec": ("Apec", apec.scrape),
        }
        if args.source not in source_map:
            print(f"Source inconnue ou désactivée: {args.source}")
            print(f"Sources actives: {', '.join(source_map)}")
            raise SystemExit(1)
        name, scraper = source_map[args.source]
        offers = scraper()
        for offer in offers:
            log.info(f"{offer.entreprise} | {offer.titre} | {offer.ville} | {offer.url}")
        log.info(f"{name}: {len(offers)} offres")
    else:
        print(json.dumps(run(dry_run=args.dry_run, scan_full=args.dry_run_scorer), indent=2, ensure_ascii=False))
