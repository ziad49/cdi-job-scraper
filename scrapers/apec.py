import argparse
from collections import Counter
import json
import random
import time

import requests
from bs4 import BeautifulSoup

import config
from models.job_offer import JobOffer
from utils.logger import get_logger
from utils.result_pool import round_robin_unique
from utils.string_utils import normalize_text

log = get_logger(__name__)

# Apec REST API (public webservices on www.apec.fr)
SEARCH_URL = "https://www.apec.fr/cms/webservices/rechercheOffre"
OFFER_URL = "https://www.apec.fr/cms/webservices/offre/public"

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)

# Apec returns a numeric reference in search results, not the displayed label.
# These are the contract-family identifiers exposed by the current public search
# service. Only the verified CDI identifier is allowed to become ``CDI``.
APEC_CONTRACT_CODE_MAP = {
    101888: "CDI",
    101887: "CDD",
    101930: "Intérim",
    20053: "Alternance",
}

_CONTRACT_FIELDS = (
    "typeContratLibelle",
    "libelleTypeContrat",
    "nomTypeContrat",
    "contractTypeLabel",
    "idNomTypeContrat",
    "typeContrat",
    "contractType",
    "contract_type",
)
_LABEL_FIELDS = ("label", "libelle", "libellé", "name", "nom", "text", "value")
_CODE_FIELDS = ("code", "id", "key")


def _normalize_contract_scalar(value: object) -> str | None:
    """Normalize one Apec scalar without ever promoting an unknown to CDI."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (dict, list, tuple)):
        return None

    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            return None
        return APEC_CONTRACT_CODE_MAP.get(int(value))

    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return APEC_CONTRACT_CODE_MAP.get(int(text))

    normalized = normalize_text(text).lower()
    # Composite labels must be classified by the most specific non-CDI marker
    # first (for example "CDD et Alternance - Contrat d'apprentissage").
    if "apprentissage" in normalized or "apprenti" in normalized:
        return "Contrat d'apprentissage"
    if "professionnalisation" in normalized:
        return "Contrat de professionnalisation"
    if "alternance" in normalized or "alternant" in normalized:
        return "Alternance"
    if "stage" in normalized or "stagiaire" in normalized or "internship" in normalized:
        return "Stage"
    if "interim" in normalized or "temporaire" in normalized:
        return "Intérim"
    if "cdd" in normalized or "duree determinee" in normalized:
        return "CDD"
    if "freelance" in normalized or "independant" in normalized:
        return "Freelance"
    if "cdi" in normalized or "duree indeterminee" in normalized or normalized == "permanent":
        return "CDI"
    return None


def _normalize_contract_value(value: object) -> str | None:
    """Accept Apec contract values represented as a scalar, object or list."""
    scalar = _normalize_contract_scalar(value)
    if scalar:
        return scalar

    if isinstance(value, dict):
        # Prefer explicit labels over IDs so an enriched detail response wins.
        for key in (*_LABEL_FIELDS, *_CONTRACT_FIELDS, *_CODE_FIELDS):
            if key in value:
                normalized = _normalize_contract_value(value[key])
                if normalized:
                    return normalized
    elif isinstance(value, (list, tuple)):
        for part in value:
            normalized = _normalize_contract_value(part)
            if normalized:
                return normalized
    return None


def _extract_contract(*payloads: dict | None) -> str:
    """Extract the first recognized Apec contract value, fail closed otherwise."""
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        for field in _CONTRACT_FIELDS:
            if field not in payload:
                continue
            normalized = _normalize_contract_value(payload[field])
            if normalized:
                return normalized
    return "Non précisé"


def _raw_contract_fields(payload: dict | None) -> dict:
    """Return just the raw contract fields for safe diagnostic logging."""
    if not isinstance(payload, dict):
        return {}
    return {key: payload[key] for key in _CONTRACT_FIELDS if key in payload}


def _get_headers() -> dict:
    return {
        "Content-Type": "application/json",
        "User-Agent": random.choice(config.USER_AGENTS),
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.apec.fr",
        "Referer": "https://www.apec.fr/candidat/recherche-emploi.html",
    }


def _search_offers(keywords: str, page: int = 0, page_size: int = 30) -> list[dict]:
    """Search one Apec result page; contract filtering remains fail-closed."""
    payload = {
        "activeFiltre": True,
        "fonctions": [],
        "lieux": [],
        "motsCles": keywords,
        "niveauxExperience": [],
        "pagination": {
            "range": min(page_size, 50),
            "startIndex": page * min(page_size, 50),
        },
        "salaireMinimum": 0,
        "salaireMaximum": 200,
        "secteursActivite": [],
        "sorts": [{"direction": "DESCENDING", "type": "DATE"}],
        "typeClient": "CADRE",
        # The public website service has no stable documented contract code.
        # Keep the known-working payload and preserve the real typeContrat on
        # each result; main.py applies the fail-closed CDI filter centrally.
        "typesContrat": [],
        "typesConvention": [],
    }

    try:
        resp = requests.post(
            SEARCH_URL, json=payload, headers=_get_headers(), timeout=15
        )

        if resp.status_code != 200:
            raise RuntimeError(
                f"Apec search '{keywords}': HTTP {resp.status_code}: {resp.text[:200]}"
            )

        data = resp.json()
        return data.get("resultats", [])

    except requests.RequestException as e:
        raise RuntimeError(f"Apec search '{keywords}': {e}") from e


def _parse_search_result(item: dict, detail: dict | None = None) -> JobOffer | None:
    """Parse a search result item into a JobOffer."""
    try:
        titre = item.get("intitule", "Sans titre")
        entreprise = item.get("nomCommercial", "") or "Entreprise non precisee"
        ville = item.get("lieuTexte", "Non precise")
        description = item.get("texteOffre", "")

        offer_id = item.get("numeroOffre", "")
        if not offer_id:
            return None

        url = f"https://www.apec.fr/candidat/recherche-emploi.html/emploi/detail-offre/{offer_id}"

        date_publication = item.get("datePublication", "")
        if date_publication:
            date_publication = date_publication[:10]

        duration = item.get("contractDuration")
        duree = f"{duration} mois" if duration else None

        return JobOffer(
            titre=titre,
            entreprise=entreprise,
            description=description,
            ville=ville,
            url=url,
            type_contrat=_extract_contract(detail, item),
            source="apec",
            date_creation=date_publication or None,
            duree=duree,
        )
    except Exception as e:
        log.warning(f"Apec: Erreur parsing offre: {e}")
        return None


def _get_offer_detail(offer_id: str) -> dict | None:
    """Fetch full offer details from Apec API (for richer descriptions)."""
    try:
        resp = requests.get(
            OFFER_URL,
            params={"numeroOffre": offer_id},
            headers=_get_headers(),
            timeout=10,
        )

        if resp.status_code != 200:
            return None

        return resp.json()

    except requests.RequestException:
        return None


def scrape(*, log_raw_contracts: bool = False) -> list[JobOffer]:
    """Scrape and normalize paginated Apec results via the public website API."""
    log.info("Apec: Début du scraping")
    buckets: list[list[JobOffer]] = []
    request_errors: list[str] = []
    raw_contract_counts: Counter[str] = Counter()

    page_size = min(config.SEARCH_RESULTS_PER_PAGE, 50)
    for page in range(config.SEARCH_PAGES_PER_QUERY):
        for query in SEARCH_QUERIES:
            try:
                results = _search_offers(query, page=page, page_size=page_size)
            except Exception as exc:
                request_errors.append(str(exc))
                if len(request_errors) >= 2:
                    raise RuntimeError("; ".join(request_errors[-2:])) from exc
                continue
            log.debug(f"Apec: '{query}' page {page + 1}: {len(results)} resultats")

            parsed_bucket = []
            for item in results:
                raw_contract = _raw_contract_fields(item)
                raw_contract_counts[
                    json.dumps(raw_contract, ensure_ascii=False, sort_keys=True)
                ] += 1
                offer = _parse_search_result(item)
                if not offer:
                    continue
                parsed_bucket.append(offer)
            buckets.append(parsed_bucket)
            time.sleep(random.uniform(0.1, 0.3))

    all_offers = round_robin_unique(
        buckets,
        config.MAX_OFFERS_PER_SOURCE,
        key=lambda offer: offer.url.lower(),
    )

    # Fetch expensive details only for offers in the configured geographic
    # zone; the central geo filter remains the final source of truth.
    from services.geo_filter import is_in_zone

    for offer in all_offers:
        if offer.description and len(offer.description.strip()) >= 200:
            continue
        if not is_in_zone(offer.ville, offer.description):
            continue
        offer_id = offer.url.split("/")[-1]
        detail = _get_offer_detail(offer_id)
        if detail:
            if log_raw_contracts:
                raw_detail = _raw_contract_fields(detail)
                if raw_detail:
                    log.info(
                        "Apec contrat brut détail %s: %s",
                        offer_id,
                        json.dumps(raw_detail, ensure_ascii=False, sort_keys=True),
                    )
            detail_contract = _extract_contract(detail)
            if detail_contract != "Non précisé":
                offer.type_contrat = detail_contract
            desc_html = detail.get("texteHtml", "")
            if desc_html:
                soup = BeautifulSoup(desc_html, "html.parser")
                offer.description = soup.get_text(separator=" ", strip=True)
            if detail.get("contact"):
                offer.contact = detail["contact"]
            if detail.get("dureeContrat"):
                offer.duree = detail["dureeContrat"]
        time.sleep(random.uniform(0.1, 0.2))

    if log_raw_contracts:
        log.info("Apec contrats bruts (recherche):")
        for raw_value, count in raw_contract_counts.most_common():
            log.info("  %s x %s", raw_value, count)

    log.info(f"Apec: {len(all_offers)} offres trouvées")
    return all_offers


def diagnose() -> dict[str, int]:
    """Run the Apec discovery stages only; never score or write to Notion."""
    from services.geo_filter import is_in_zone
    from utils.deduplicator import deduplicate_offers

    offers = scrape(log_raw_contracts=True)
    cdi = [offer for offer in offers if offer.type_contrat == "CDI"]
    unique = deduplicate_offers(cdi)
    geographic = [
        offer for offer in unique if is_in_zone(offer.ville, offer.description)
    ]
    stats = {
        "raw": len(offers),
        "cdi": len(cdi),
        "non_cdi": len(offers) - len(cdi),
        "after_dedup": len(unique),
        "after_geo": len(geographic),
        # These are exactly the offers handed to score_offers by main.py. The
        # diagnostic intentionally stops before the scorer and Notion.
        "sent_to_scoring": len(geographic),
    }
    print(f"Apec brut: {stats['raw']}")
    print(f"CDI reconnus: {stats['cdi']}")
    print(f"non-CDI supprimés: {stats['non_cdi']}")
    print(f"après dédup: {stats['after_dedup']}")
    print(f"après géographie: {stats['after_geo']}")
    print(f"envoyés au scoring: {stats['sent_to_scoring']}")
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Diagnostic Apec sans scoring ni Notion")
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="scrape Apec, log les contrats bruts et affiche les compteurs",
    )
    args = parser.parse_args()
    if args.diagnose:
        diagnose()
    else:
        parser.print_help()
