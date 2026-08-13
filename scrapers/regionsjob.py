"""
Scraper RegionsJob (groupe HelloWork, structure similaire).
URL : https://www.regionsjob.com/emplois/recherche.html?...

Apply natif possible si compte connecté (même infra que HelloWork via le groupe).
"""
import random
import re
import time

import requests
from bs4 import BeautifulSoup

import config
from models.job_offer import JobOffer
from services.offer_description import fetch_offer_description
from utils.logger import get_logger

log = get_logger(__name__)

BASE_URL = "https://www.regionsjob.com/emplois/recherche.html"

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)

SEARCH_LOCATIONS = ["France"]  # scope national


def _get_headers() -> dict:
    return {
        "User-Agent": random.choice(config.USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Referer": "https://www.regionsjob.com/",
        "DNT": "1",
    }


def _search(query: str, location: str = "France", max_results: int = 50) -> list[JobOffer]:
    offers = []
    params = {"k": query, "l": location, "c": "CDI"}

    try:
        session = requests.Session()
        session.headers.update(_get_headers())
        resp = session.get(BASE_URL, params=params, timeout=15)
        if resp.status_code != 200:
            log.warning(f"RegionsJob HTTP {resp.status_code} for '{query}'@'{location}'")
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        # Pattern même que HelloWork (groupe Regionsjob)
        job_links = soup.select('a[href*="/emplois/"]')
        seen_hrefs = set()

        for link in job_links:
            if len(offers) >= max_results:
                break
            try:
                href = link.get("href", "")
                if not href or not re.search(r"/emplois/\d+\.html", href):
                    continue
                if not href.startswith("http"):
                    href = f"https://www.regionsjob.com{href}"
                if href in seen_hrefs:
                    continue
                seen_hrefs.add(href)

                # Walk up to <li> card
                card = link
                parent = link.parent
                for _ in range(10):
                    if parent and parent.name == "li":
                        card = parent
                        break
                    if parent:
                        parent = parent.parent

                title_input = card.select_one('input[name="title"]')
                company_input = card.select_one('input[name="company"]')
                titre = title_input.get("value", "") if title_input else link.get_text(strip=True)
                entreprise = company_input.get("value", "") if company_input else "Inconnue"
                if not titre or len(titre) < 3:
                    continue

                ville = "Non precise"
                duree = None
                for line in card.get_text(separator="\n", strip=True).split("\n"):
                    line = line.strip()
                    if re.search(r"[\w-]+\s*-\s*\d{2,3}\s*$", line):
                        ville = line
                    elif re.search(r"\d+\s*mois", line.lower()) and "il y a" not in line.lower():
                        duree = line

                description = fetch_offer_description(href, title=titre, company=entreprise)
                if not description:
                    description = f"Offre RegionsJob : {titre}"

                offers.append(JobOffer(
                    titre=titre,
                    entreprise=entreprise,
                    description=description,
                    ville=ville,
                    url=href,
                    type_contrat="CDI",
                    source="regionsjob",
                    duree=duree,
                ))
                time.sleep(random.uniform(0.3, 0.8))
            except Exception as e:
                log.warning(f"RegionsJob: parsing error {e}")
                continue
    except requests.RequestException as e:
        log.warning(f"RegionsJob '{query}'@'{location}': {e}")
    return offers


def scrape() -> list[JobOffer]:
    log.info(f"RegionsJob: début ({len(SEARCH_QUERIES)} queries × {len(SEARCH_LOCATIONS)} locations)")
    all_offers: list[JobOffer] = []
    seen_urls: set[str] = set()

    for query in SEARCH_QUERIES:
        for location in SEARCH_LOCATIONS:
            for offer in _search(query, location):
                if offer.url.lower() not in seen_urls:
                    seen_urls.add(offer.url.lower())
                    all_offers.append(offer)
            time.sleep(random.uniform(1.0, 2.0))
            if len(all_offers) >= config.MAX_OFFERS_PER_SOURCE:
                break
        if len(all_offers) >= config.MAX_OFFERS_PER_SOURCE:
            break

    log.info(f"RegionsJob: {len(all_offers)} offres uniques")
    return all_offers[: config.MAX_OFFERS_PER_SOURCE]
