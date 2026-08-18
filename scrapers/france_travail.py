import argparse
import re
import time

import requests

import config
from models.job_offer import JobOffer
from utils.logger import get_logger
from utils.result_pool import round_robin_unique
from utils.string_utils import normalize_text

log = get_logger(__name__)

_CONTENT_RANGE_RE = re.compile(
    r"^(?:[A-Za-z]+\s+)?(?P<start>\d+)-(?P<end>\d+)/(?P<total>\d+|\*)$"
)


def _get_access_token() -> str:
    """Get OAuth2 access token from France Travail."""
    resp = requests.post(
        config.FRANCE_TRAVAIL_TOKEN_URL,
        params={"realm": "/partenaire"},
        data={
            "grant_type": "client_credentials",
            "client_id": config.FRANCE_TRAVAIL_CLIENT_ID,
            "client_secret": config.FRANCE_TRAVAIL_CLIENT_SECRET,
            "scope": "api_offresdemploiv2 o2dsoffre",
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=30,
    )
    if resp.status_code != 200:
        # Do not log the response body: an OAuth provider may echo diagnostic
        # request data, including a client identifier.
        log.error(f"France Travail auth response: HTTP {resp.status_code}")
    resp.raise_for_status()
    return resp.json()["access_token"]


def _search_offers(
    token: str,
    keywords: str,
    start: int = 0,
    page_size: int = 50,
    department: str | None = None,
) -> list[dict]:
    """Search one page of CDI offers with the official v2 API."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }

    page_size = max(1, min(page_size, 150))
    end = start + page_size - 1
    params = [
        ("motsCles", keywords),
        ("typeContrat", "CDI"),
        ("range", f"{start}-{end}"),
    ]
    if department:
        params.append(("departement", department))

    try:
        resp = requests.get(
            config.FRANCE_TRAVAIL_API_URL,
            headers=headers,
            params=params,
            timeout=30,
        )

        if resp.status_code == 204:
            return []

        if resp.status_code not in {200, 206}:
            raise RuntimeError(
                f"France Travail search '{keywords}': HTTP {resp.status_code} - {resp.text[:200]}"
            )

        # France Travail normally answers ranged searches with 206 and headers
        # such as ``Content-Range: offres 0-29/123``. The query already advances
        # by the requested page size, so no alternate cursor is necessary.
        response_headers = getattr(resp, "headers", {}) or {}
        content_range = response_headers.get("Content-Range", "")
        accept_ranges = response_headers.get("Accept-Ranges", "")
        if content_range:
            match = _CONTENT_RANGE_RE.match(content_range.strip())
            if match:
                actual_start = int(match.group("start"))
                actual_end = int(match.group("end"))
                total = match.group("total")
                log.debug(
                    "France Travail pagination: demandé %s-%s, reçu %s-%s/%s "
                    "(Accept-Ranges=%s)",
                    start,
                    end,
                    actual_start,
                    actual_end,
                    total,
                    accept_ranges or "non précisé",
                )
                if actual_start != start or actual_end > end:
                    log.warning(
                        "France Travail pagination inattendue: demandé %s-%s, "
                        "Content-Range=%s",
                        start,
                        end,
                        content_range,
                    )
            else:
                log.warning(
                    "France Travail Content-Range non reconnu: %s", content_range
                )
        elif resp.status_code == 206:
            log.debug("France Travail: HTTP 206 sans Content-Range")

        data = resp.json()
        return data.get("resultats", [])

    except requests.RequestException as e:
        raise RuntimeError(f"France Travail search '{keywords}': {e}") from e


def _parse_offer(raw: dict) -> JobOffer:
    """Parse a raw France Travail offer into JobOffer."""
    lieu = raw.get("lieuTravail", {})
    ville = lieu.get("libelle", "Non précisé")

    type_contrat = raw.get("typeContratLibelle") or raw.get("typeContrat") or "CDI"

    description = raw.get("description", "")
    if not description:
        description = raw.get("appellationlibelle", "")

    # Durée et dates
    date_debut = raw.get("dateCreation", "")[:10]  # Date publication YYYY-MM-DD
    date_contrat = raw.get("dateActualisation", "")[:10]

    # Durée du contrat
    duree_parts = []
    if raw.get("typeContrat") and raw.get("typeContratLibelle"):
        duree_parts.append(raw["typeContratLibelle"])
    if raw.get("dureeTravailLibelleConverti"):
        duree_parts.append(raw["dureeTravailLibelleConverti"])
    # Certaines offres ont un champ "dureeContrat" ou dans la description
    if raw.get("experienceLibelle"):
        duree_parts.append(f"Exp: {raw['experienceLibelle']}")
    duree = " | ".join(duree_parts) if duree_parts else None

    contact_info = ""
    contact = raw.get("contact", {})
    if contact:
        parts = []
        if contact.get("nom"):
            parts.append(contact["nom"])
        if contact.get("courriel"):
            parts.append(contact["courriel"])
        contact_info = " - ".join(parts)

    offer_id = raw.get("id", "")
    url = f"https://candidat.francetravail.fr/offres/recherche/detail/{offer_id}"
    if raw.get("origineOffre", {}).get("urlOrigine"):
        url = raw["origineOffre"]["urlOrigine"]

    return JobOffer(
        titre=raw.get("intitule", "Sans titre"),
        entreprise=raw.get("entreprise", {}).get("nom", "Entreprise non précisée"),
        description=description,
        ville=ville,
        url=url,
        type_contrat=type_contrat,
        source="france_travail",
        contact=contact_info or None,
        date_debut=date_contrat or date_debut or None,
        duree=duree,
        date_creation=date_debut or None,
    )


def scrape(*, access_token: str | None = None) -> list[JobOffer]:
    """Scrape CDI offers in the configured departments."""
    log.info("France Travail: Début du scraping")

    if not config.FRANCE_TRAVAIL_CLIENT_ID or not config.FRANCE_TRAVAIL_CLIENT_SECRET:
        raise RuntimeError(
            "FRANCE_TRAVAIL_CLIENT_ID / FRANCE_TRAVAIL_CLIENT_SECRET absents"
        )

    if access_token:
        token = access_token
    else:
        try:
            token = _get_access_token()
        except Exception as e:
            raise RuntimeError(f"authentification OAuth impossible: {e}") from e

    buckets: list[list[dict]] = []
    request_errors: list[str] = []

    page_size = min(config.SEARCH_RESULTS_PER_PAGE, 150)
    departments = config.SEARCH_DEPARTMENTS or [None]

    # Page first, then query/department: the global cap is shared fairly
    # instead of being consumed by the first keyword.
    for page in range(config.SEARCH_PAGES_PER_QUERY):
        for keywords in config.SEARCH_KEYWORDS:
            for department in departments:
                try:
                    raw_offers = _search_offers(
                        token,
                        keywords,
                        start=page * page_size,
                        page_size=page_size,
                        department=department,
                    )
                except Exception as exc:
                    request_errors.append(str(exc))
                    if len(request_errors) >= 2:
                        raise RuntimeError("; ".join(request_errors[-2:])) from exc
                    continue
                buckets.append(raw_offers)
                time.sleep(0.1)

    selected_raw = round_robin_unique(
        buckets,
        config.MAX_OFFERS_PER_SOURCE,
        key=lambda raw: str(raw.get("id", "")),
    )
    all_offers: list[JobOffer] = []
    for raw in selected_raw:
        offer_id = raw.get("id", "")

        # A France Travail hosted offer is still a valid CDI. If a direct
        # application URL exists, prefer it; otherwise keep the official URL.
        contact = raw.get("contact", {}) or {}
        direct_url = contact.get("urlPostulation") or ""
        origin_url = raw.get("origineOffre", {}).get("urlOrigine") or ""
        if direct_url and (not origin_url or "francetravail.fr" in origin_url):
            raw.setdefault("origineOffre", {})["urlOrigine"] = direct_url

        try:
            all_offers.append(_parse_offer(raw))
        except Exception as e:
            log.warning(f"France Travail: Erreur parsing offre {offer_id}: {e}")

    log.info(f"France Travail: {len(all_offers)} offres trouvées")
    return all_offers


def _is_cdi(offer: JobOffer) -> bool:
    """Apply the same fail-closed contract recognition as the central pipeline."""
    contract = normalize_text(str(offer.type_contrat or "")).lower()
    return any(
        token in contract for token in ("cdi", "duree indeterminee", "permanent")
    )


def _safe_error(exc: BaseException, *extra_secrets: str) -> str:
    """Remove configured OAuth credentials from any diagnostic error message."""
    message = str(exc)
    for secret in (
        config.FRANCE_TRAVAIL_CLIENT_ID,
        config.FRANCE_TRAVAIL_CLIENT_SECRET,
        *extra_secrets,
    ):
        if secret:
            message = message.replace(secret, "<masqué>")
    return message


def diagnose() -> dict[str, int]:
    """Run France Travail discovery stages without scoring or Notion writes."""
    from services.geo_filter import is_in_zone
    from utils.deduplicator import deduplicate_offers

    if not config.FRANCE_TRAVAIL_CLIENT_ID or not config.FRANCE_TRAVAIL_CLIENT_SECRET:
        print(
            "Authentification OAuth : ERREUR — "
            "FRANCE_TRAVAIL_CLIENT_ID / FRANCE_TRAVAIL_CLIENT_SECRET absents"
        )
        raise RuntimeError("identifiants OAuth France Travail absents")

    try:
        token = _get_access_token()
    except Exception as exc:
        print(f"Authentification OAuth : ERREUR — {_safe_error(exc)}")
        raise RuntimeError("authentification OAuth France Travail impossible") from exc

    print("Authentification OAuth : OK")

    try:
        offers = scrape(access_token=token)
    except Exception as exc:
        print(f"Erreur HTTP/API pendant le scraping : {_safe_error(exc, token)}")
        raise

    cdi_offers = [offer for offer in offers if _is_cdi(offer)]
    unique_offers = deduplicate_offers(cdi_offers)
    geographic_offers = [
        offer
        for offer in unique_offers
        if is_in_zone(offer.ville, offer.description)
    ]

    stats = {
        "raw": len(offers),
        "cdi": len(cdi_offers),
        "non_cdi": len(offers) - len(cdi_offers),
        "after_dedup": len(unique_offers),
        "after_geo": len(geographic_offers),
    }

    print(f"Offres brutes récupérées : {stats['raw']}")
    print(f"CDI reconnus : {stats['cdi']}")
    print(f"Non-CDI supprimés : {stats['non_cdi']}")
    print(f"Après déduplication : {stats['after_dedup']}")
    print(f"Après filtre géographique : {stats['after_geo']}")
    return stats


def _main() -> int:
    parser = argparse.ArgumentParser(
        description="Diagnostic France Travail sans scoring ni Notion"
    )
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="teste OAuth puis exécute les étapes locales de découverte",
    )
    args = parser.parse_args()
    if not args.diagnose:
        parser.print_help()
        return 0
    try:
        diagnose()
    except Exception:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
