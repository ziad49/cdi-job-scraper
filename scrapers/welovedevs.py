"""
Scraper WeLoveDevs.com — site jobs tech/dev FR, focus alternance pour étudiants.
Le site expose un endpoint JSON public via Algolia.

Apply natif possible via form WeLoveDevs ou apply email direct.
"""
import random
import time
from urllib.parse import urlencode

import requests

import config
from models.job_offer import JobOffer
from utils.logger import get_logger

log = get_logger(__name__)

# WeLoveDevs utilise Algolia comme moteur de recherche
ALGOLIA_APP_ID = "1ZQDHHK53Q"
ALGOLIA_API_KEY = "57b7ec8e3c4ff37dba6e2ee52bf0c3da"  # public search-only key
ALGOLIA_INDEX = "offers"
ALGOLIA_URL = f"https://{ALGOLIA_APP_ID}-dsn.algolia.net/1/indexes/{ALGOLIA_INDEX}/query"

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)


def _search(query: str, max_results: int = 20) -> list[JobOffer]:
    offers = []
    headers = {
        "X-Algolia-API-Key": ALGOLIA_API_KEY,
        "X-Algolia-Application-Id": ALGOLIA_APP_ID,
        "Content-Type": "application/json",
        "User-Agent": random.choice(config.USER_AGENTS),
    }

    payload = {
        "query": query,
        "hitsPerPage": max_results,
        "filters": "contract:'apprenticeship' OR contract:'alternance' OR contract:'professionalization'",
    }

    try:
        resp = requests.post(ALGOLIA_URL, json=payload, headers=headers, timeout=15)
        if resp.status_code != 200:
            log.warning(f"WeLoveDevs HTTP {resp.status_code} for '{query}'")
            return []
        hits = resp.json().get("hits", [])
        for hit in hits:
            try:
                slug = hit.get("slug") or hit.get("objectID", "")
                titre = hit.get("title") or query
                entreprise = (hit.get("company", {}) or {}).get("name", "Inconnue") if isinstance(hit.get("company"), dict) else (hit.get("company") or "Inconnue")
                description = hit.get("description") or hit.get("mission") or ""
                if isinstance(description, list):
                    description = " ".join(str(d) for d in description)
                ville = hit.get("location") or hit.get("city") or "Non precise"
                if isinstance(ville, dict):
                    ville = ville.get("name") or ville.get("city") or "Non precise"
                url = f"https://welovedevs.com/fr/jobs/{slug}" if slug else hit.get("url", "")
                date_creation = hit.get("publishedAt") or hit.get("created_at") or None
                if date_creation and len(str(date_creation)) > 10:
                    date_creation = str(date_creation)[:10]

                offers.append(JobOffer(
                    titre=titre,
                    entreprise=entreprise,
                    description=description[:3000],
                    ville=str(ville),
                    url=url,
                    type_contrat="Alternance",
                    source="welovedevs",
                    date_creation=date_creation,
                ))
            except Exception as e:
                log.warning(f"WeLoveDevs: parse error {e}")
    except requests.RequestException as e:
        log.warning(f"WeLoveDevs '{query}': {e}")
    return offers


def scrape() -> list[JobOffer]:
    log.info(f"WeLoveDevs: début ({len(SEARCH_QUERIES)} queries)")
    all_offers: list[JobOffer] = []
    seen_urls: set[str] = set()
    for query in SEARCH_QUERIES:
        for offer in _search(query):
            if offer.url and offer.url.lower() not in seen_urls:
                seen_urls.add(offer.url.lower())
                all_offers.append(offer)
        time.sleep(random.uniform(1.0, 2.0))
    log.info(f"WeLoveDevs: {len(all_offers)} offres uniques")
    return all_offers[: config.MAX_OFFERS_PER_SOURCE]
