"""
Scraper Indeed France via le RSS feed officiel.

Pourquoi RSS et pas HTML scraping :
  Indeed bloque agressivement les requêtes HTTP non-navigateur (Cloudflare 403).
  Le RSS feed est public et stable : https://fr.indeed.com/rss?q=<query>&l=<location>
  Format Atom/RSS classique → BeautifulSoup XML parser.

Pattern URL :
  https://fr.indeed.com/rss?q=alternance+data+scientist&l=&radius=50
  → entries avec <title>, <link>, <description>, <pubDate>, <author>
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

RSS_URL = "https://fr.indeed.com/rss"

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)


def _headers() -> dict:
    return {
        "User-Agent": random.choice(config.USER_AGENTS),
        "Accept": "application/rss+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9",
        "Referer": "https://fr.indeed.com/",
    }


def _parse_indeed_link(link: str) -> str:
    """Indeed RSS links point to /viewjob?jk=<id> - keep them as-is."""
    return link.strip()


def _search(query: str, max_results: int = 25) -> list[JobOffer]:
    offers: list[JobOffer] = []
    try:
        session = requests.Session()
        session.headers.update(_headers())
        resp = session.get(RSS_URL, params={"q": query, "radius": "100"}, timeout=15)
        if resp.status_code != 200:
            log.warning(f"Indeed RSS: HTTP {resp.status_code} for '{query}'")
            return offers

        soup = BeautifulSoup(resp.content, "xml")
        items = soup.find_all("item")
        for it in items[:max_results]:
            try:
                titre = (it.title.text or "").strip()
                link = _parse_indeed_link(it.link.text or "")
                desc = (it.description.text or "").strip()
                # Strip HTML inside description
                desc_soup = BeautifulSoup(desc, "html.parser")
                description = desc_soup.get_text(" ", strip=True)
                # author often holds "Company - Location"
                author = ""
                if it.author:
                    author = (it.author.text or "").strip()
                entreprise = author
                ville = ""
                # Title format on Indeed is: "Job Title - Company - Location"
                if " - " in titre:
                    parts = [p.strip() for p in titre.split(" - ")]
                    titre_clean = parts[0]
                    if len(parts) >= 3:
                        if not entreprise:
                            entreprise = parts[1]
                        ville = parts[-1]
                    elif len(parts) == 2 and not entreprise:
                        entreprise = parts[1]
                    titre = titre_clean

                # Filter: only alternance offers
                hay = (titre + " " + description).lower()
                if not any(w in hay for w in ("alternance", "apprentissage", "professionnalisation")):
                    continue

                offers.append(JobOffer(
                    titre=titre,
                    entreprise=entreprise or "Inconnue",
                    description=description[:1500],
                    ville=ville or "Non precise",
                    url=link,
                    type_contrat="Alternance",
                    source="indeed",
                ))
            except Exception as e:
                log.debug(f"Indeed RSS parse error: {e}")
                continue
    except Exception as e:
        log.error(f"Indeed RSS scrape failed for '{query}': {e}")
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
        time.sleep(random.uniform(0.5, 1.0))
    log.info(f"Indeed (RSS): {len(all_offers)} offres uniques")
    return all_offers
