"""
Scraper JobTeaser — plateforme étudiante majeure FR, gros volume alternance.
URL : https://www.jobteaser.com/fr/job-offers?...

Apply natif souvent via form JobTeaser ou redirection ATS partenaire.
"""
import random
import re
import time
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

import config
from models.job_offer import JobOffer
from utils.logger import get_logger

log = get_logger(__name__)

BASE_URL = "https://www.jobteaser.com/fr/job-offers"

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)


def _get_headers() -> dict:
    return {
        "User-Agent": random.choice(config.USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Referer": "https://www.jobteaser.com/",
        "DNT": "1",
    }


def _search(query: str, max_results: int = 20) -> list[JobOffer]:
    offers = []
    # JobTeaser supporte plusieurs paramètres : keywords, contract_type
    params = {
        "keywords": query,
        "contract_types[]": "apprenticeship",  # alternance
    }

    try:
        session = requests.Session()
        session.headers.update(_get_headers())
        resp = session.get(BASE_URL, params=params, timeout=15)
        if resp.status_code != 200:
            log.warning(f"JobTeaser HTTP {resp.status_code} for '{query}'")
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        # JobTeaser utilise des cards <article> ou <li> avec href vers /fr/job-offers/{id}
        cards = soup.select('a[href*="/fr/job-offers/"], article')

        seen_hrefs = set()
        for elem in cards:
            if len(offers) >= max_results:
                break
            try:
                # Trouver le lien job
                link = elem if elem.name == "a" else elem.select_one('a[href*="/fr/job-offers/"]')
                if not link:
                    continue
                href = link.get("href", "")
                if not href or "/fr/job-offers/" not in href or href.endswith("/fr/job-offers/"):
                    continue
                if not href.startswith("http"):
                    href = f"https://www.jobteaser.com{href}"
                if href in seen_hrefs:
                    continue
                seen_hrefs.add(href)

                # Title (souvent dans h2 / h3 / [data-test=job-title])
                title_el = (elem.select_one('h2') or elem.select_one('h3')
                            or elem.select_one('[data-test*=title]'))
                titre = title_el.get_text(strip=True) if title_el else link.get_text(strip=True)
                if not titre or len(titre) < 3:
                    continue

                # Company
                company_el = (elem.select_one('[data-test*=company]')
                              or elem.select_one('[class*=company i]'))
                entreprise = company_el.get_text(strip=True) if company_el else "Inconnue"

                # Location
                loc_el = (elem.select_one('[data-test*=location]')
                          or elem.select_one('[class*=location i]'))
                ville = loc_el.get_text(strip=True) if loc_el else "Non precise"

                offers.append(JobOffer(
                    titre=titre,
                    entreprise=entreprise,
                    description=f"Offre JobTeaser : {titre} chez {entreprise}",  # description fetched later via offer_description
                    ville=ville,
                    url=href,
                    type_contrat="Alternance",
                    source="jobteaser",
                ))
            except Exception as e:
                log.warning(f"JobTeaser parse error: {e}")
                continue
    except requests.RequestException as e:
        log.warning(f"JobTeaser '{query}': {e}")
    return offers


def scrape() -> list[JobOffer]:
    log.info(f"JobTeaser: début ({len(SEARCH_QUERIES)} queries)")
    all_offers: list[JobOffer] = []
    seen_urls: set[str] = set()
    for query in SEARCH_QUERIES:
        for offer in _search(query):
            if offer.url.lower() not in seen_urls:
                seen_urls.add(offer.url.lower())
                all_offers.append(offer)
        time.sleep(random.uniform(1.5, 3.0))
    log.info(f"JobTeaser: {len(all_offers)} offres uniques")
    return all_offers[: config.MAX_OFFERS_PER_SOURCE]
