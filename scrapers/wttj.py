import random
import time
from datetime import datetime

import requests

import config
from models.job_offer import JobOffer
from services.offer_description import fetch_offer_description
from utils.logger import get_logger
from utils.result_pool import round_robin_unique

log = get_logger(__name__)

# WTTJ uses Algolia for search
ALGOLIA_APP_ID = "CSEKHVMS53"
ALGOLIA_API_KEY = config.WTTJ_ALGOLIA_API_KEY
ALGOLIA_INDEX = "wttj_jobs_production_fr"
ALGOLIA_URL = (
    f"https://{ALGOLIA_APP_ID}-dsn.algolia.net/1/indexes/{ALGOLIA_INDEX}/query"
)

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)


def _convert_timestamp(value) -> str | None:
    """Convert a Unix timestamp (int/float) or ISO string to YYYY-MM-DD."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value).strftime("%Y-%m-%d")
        except (ValueError, OSError):
            return None
    if isinstance(value, str):
        return value[:10] if len(value) >= 10 else value
    return None


def _search_algolia(
    query: str, page: int = 0, page_size: int = 30
) -> list[JobOffer]:
    """Search one WTTJ Algolia page."""
    offers = []

    headers = {
        "X-Algolia-Application-Id": ALGOLIA_APP_ID,
        "X-Algolia-API-Key": ALGOLIA_API_KEY,
        "Content-Type": "application/json",
        "Origin": "https://www.welcometothejungle.com",
        "Referer": "https://www.welcometothejungle.com/",
    }

    payload = {
        "query": query,
        "hitsPerPage": min(page_size, 30),
        "page": page,
        "facetFilters": [["contract_type:full_time"]],
        "attributesToRetrieve": [
            "name",
            "slug",
            "summary",
            "profile",
            "key_missions",
            "contract_type",
            "offices",
            "organization",
            "published_at",
            "new_profession",
            "contract_duration_minimum",
            "contract_duration_maximum",
        ],
    }

    try:
        resp = requests.post(
            ALGOLIA_URL,
            json=payload,
            headers=headers,
            timeout=15,
        )

        if resp.status_code != 200:
            raise RuntimeError(f"WTTJ Algolia HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        hits = data.get("hits", [])

        for hit in hits:
            try:
                org = hit.get("organization", {}) or {}
                offices = hit.get("offices", []) or []
                first_office = offices[0] if offices else {}
                org_slug = org.get("slug", "")
                job_slug = hit.get("slug", "")

                url = ""
                if org_slug and job_slug:
                    url = f"https://www.welcometothejungle.com/fr/companies/{org_slug}/jobs/{job_slug}"

                def _flatten(val) -> str:
                    """Convert Algolia field (str, list, dict) to a clean string."""
                    if not val:
                        return ""
                    if isinstance(val, str):
                        return val.strip()
                    if isinstance(val, list):
                        return "\n".join(_flatten(item) for item in val if item).strip()
                    if isinstance(val, dict):
                        # Sometimes Algolia returns rich-text dicts like {"text": "..."}
                        for key in ("text", "content", "value"):
                            if key in val:
                                return _flatten(val[key])
                        return ""
                    return str(val).strip()

                description_parts = [
                    _flatten(hit.get("summary")),
                    _flatten(hit.get("key_missions")),
                    _flatten(hit.get("profile")),
                ]
                description = "\n\n".join(p for p in description_parts if p)

                # Extract duration
                dur_min = hit.get("contract_duration_minimum")
                dur_max = hit.get("contract_duration_maximum")
                duree = None
                if dur_min and dur_max:
                    duree = f"{dur_min}-{dur_max} mois"
                elif dur_min:
                    duree = f"{dur_min} mois"

                offer = JobOffer(
                    titre=hit.get("name", "Sans titre"),
                    entreprise=org.get("name", "Inconnue"),
                    description=description,
                    ville=first_office.get("city", "Non précisé"),
                    url=url,
                    type_contrat="CDI",
                    source="wttj",
                    date_creation=_convert_timestamp(hit.get("published_at")),
                    duree=duree,
                )
                if offer.url:
                    offers.append(offer)
            except Exception as e:
                log.warning(f"WTTJ: Erreur parsing offre: {e}")

    except requests.RequestException as e:
        raise RuntimeError(f"WTTJ Algolia search '{query}': {e}") from e

    return offers


def scrape() -> list[JobOffer]:
    """Scrape paginated Welcome to the Jungle CDI offers."""
    log.info("WTTJ: Debut du scraping")
    buckets: list[list[JobOffer]] = []
    request_errors: list[str] = []

    page_size = min(config.SEARCH_RESULTS_PER_PAGE, 30)
    for page in range(config.SEARCH_PAGES_PER_QUERY):
        for query in SEARCH_QUERIES:
            try:
                offers = _search_algolia(query, page=page, page_size=page_size)
            except Exception as exc:
                request_errors.append(str(exc))
                if len(request_errors) >= 2:
                    raise RuntimeError("; ".join(request_errors[-2:])) from exc
                continue
            buckets.append(offers)
            time.sleep(random.uniform(0.1, 0.3))

    all_offers = round_robin_unique(
        buckets,
        config.MAX_OFFERS_PER_SOURCE,
        key=lambda offer: offer.url.lower(),
    )

    from services.geo_filter import is_in_zone

    for offer in all_offers:
        if not is_in_zone(offer.ville, offer.description):
            continue
        full_description = fetch_offer_description(
            offer.url,
            title=offer.titre,
            company=offer.entreprise,
        )
        if full_description:
            offer.description = full_description
        time.sleep(random.uniform(0.1, 0.2))

    log.info(f"WTTJ: {len(all_offers)} offres trouvees")
    return all_offers
