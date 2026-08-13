import time

import requests

import config
from models.job_offer import JobOffer
from utils.logger import get_logger
from utils.result_pool import round_robin_unique

log = get_logger(__name__)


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
        log.error(f"France Travail auth response: {resp.status_code} - {resp.text}")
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

        if resp.status_code != 200:
            raise RuntimeError(
                f"France Travail search '{keywords}': HTTP {resp.status_code} - {resp.text[:200]}"
            )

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


def scrape() -> list[JobOffer]:
    """Scrape CDI offers in the configured departments."""
    log.info("France Travail: Début du scraping")

    if not config.FRANCE_TRAVAIL_CLIENT_ID or not config.FRANCE_TRAVAIL_CLIENT_SECRET:
        raise RuntimeError(
            "FRANCE_TRAVAIL_CLIENT_ID / FRANCE_TRAVAIL_CLIENT_SECRET absents"
        )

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
