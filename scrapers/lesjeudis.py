"""
Scraper LesJeudis.com — site spécialisé alternance/stage tech.

LesJeudis utilise une recherche GET classique avec URL pattern :
  https://www.lesjeudis.com/recherche?keywords=<query>&contract_types[]=alternance

Cartes d'offres : <a class="job-card-link"> ou <article class="job-card">.
"""

from __future__ import annotations

import random
import re
import time

import requests
from bs4 import BeautifulSoup

import config
from models.job_offer import JobOffer
from utils.logger import get_logger

log = get_logger(__name__)

BASE_URL = "https://www.lesjeudis.com"
SEARCH_URL = f"{BASE_URL}/recherche"

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)


def _headers() -> dict:
    return {
        "User-Agent": random.choice(config.USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Referer": BASE_URL + "/",
    }


def _search(query: str, max_results: int = 20) -> list[JobOffer]:
    offers: list[JobOffer] = []
    try:
        session = requests.Session()
        session.headers.update(_headers())
        params = {"keywords": query}
        resp = session.get(SEARCH_URL, params=params, timeout=15)
        if resp.status_code != 200:
            log.warning(f"LesJeudis: HTTP {resp.status_code} for '{query}'")
            return offers

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = (
            soup.select("article.job-card")
            or soup.select(".jobtype-card")
            or soup.select('[class*="job-card"]')
            or soup.select('a[href*="/emploi/"]')
        )

        seen = set()
        for card in cards:
            if len(offers) >= max_results:
                break
            try:
                a = card.find("a") if hasattr(card, "find") and card.name != "a" else card
                if a is None or not getattr(a, "get", None):
                    continue
                href = a.get("href", "")
                if not href:
                    continue
                if not href.startswith("http"):
                    href = BASE_URL + href
                if href in seen:
                    continue
                seen.add(href)

                titre = (card.select_one("h2") or card.select_one("h3") or a).get_text(strip=True)
                if not titre or len(titre) < 5:
                    continue

                # Company / location
                entreprise = ""
                ville = ""
                meta_el = card.select_one(".job-card-company") or card.select_one('[class*="company"]')
                if meta_el:
                    entreprise = meta_el.get_text(strip=True)
                loc_el = card.select_one(".job-card-location") or card.select_one('[class*="location"]')
                if loc_el:
                    ville = loc_el.get_text(strip=True)

                # If we can't find an alternance contract marker, skip
                card_text = card.get_text(" ", strip=True).lower()
                if "alternance" not in card_text and "apprentissage" not in card_text and "professionnalisation" not in card_text:
                    continue

                offers.append(JobOffer(
                    titre=titre,
                    entreprise=entreprise or "Inconnue",
                    description=card_text[:500],
                    ville=ville or "Non precise",
                    url=href,
                    type_contrat="Alternance",
                    source="lesjeudis",
                ))
                time.sleep(random.uniform(0.2, 0.5))
            except Exception as e:
                log.debug(f"LesJeudis card parse error: {e}")
                continue

    except Exception as e:
        log.error(f"LesJeudis scrape failed for '{query}': {e}")
    return offers


def scrape() -> list[JobOffer]:
    """Entry point used by main.py."""
    all_offers: list[JobOffer] = []
    seen_urls = set()
    for q in SEARCH_QUERIES:
        for o in _search(q):
            key = o.url.strip().rstrip("/").lower()
            if key in seen_urls:
                continue
            seen_urls.add(key)
            all_offers.append(o)
        time.sleep(random.uniform(0.6, 1.2))
    log.info(f"LesJeudis: {len(all_offers)} offres uniques")
    return all_offers
