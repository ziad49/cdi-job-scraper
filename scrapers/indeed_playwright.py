"""
Scraper Indeed via Playwright headless (bypass Cloudflare).

Indeed bloque les requêtes HTTP simples avec Cloudflare. Solution : utiliser
un vrai navigateur Chrome via Playwright, qui passe le challenge automatiquement.

Pré-requis : playwright + chromium installé. Si pas dispo, le scraper renvoie
une liste vide et logge un warning (pas de crash).
"""

from __future__ import annotations

import random
import re
import time
from urllib.parse import urlencode

from models.job_offer import JobOffer
from utils.logger import get_logger

log = get_logger(__name__)

SEARCH_QUERIES = [
    "développeur front end",
    "développeur frontend",
    "frontend developer",
    "développeur React",
    "développeur Angular",
    "développeur full stack",
    "full stack developer",
    "développeur back end",
    "développeur backend",
    "backend developer",
    "développeur web",
    "software engineer",
    "ingénieur logiciel",
    "développeur Java",
    "Java developer",
]


def _scrape_one_query(page, query: str, max_results: int = 25) -> list[JobOffer]:
    """Scrape Indeed search page for one query via Playwright."""
    offers: list[JobOffer] = []
    params = {"q": query, "l": "France", "radius": "100"}
    url = "https://fr.indeed.com/jobs?" + urlencode(params)

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
        for _ in range(2):
            page.evaluate("window.scrollBy(0, 600)")
            page.wait_for_timeout(800)

        jobs = page.evaluate("""
            () => {
                // Indeed structure changes — we work from data-jk and search the whole card subtree
                const cards = document.querySelectorAll('[data-jk]');
                const seen = new Set();
                const out = [];
                cards.forEach(card => {
                    const jk = card.getAttribute('data-jk');
                    if (!jk || seen.has(jk)) return;
                    seen.add(jk);
                    // Walk up to the closest job card container
                    let container = card.closest('[class*="job_seen"], li, div.cardOutline, div.tapItem');
                    if (!container) container = card.parentElement?.parentElement || card;
                    // Title: span[title] inside h2, or aria-label
                    const titleSpan = container.querySelector('h2 span[title], h2.jobTitle span, h2 a span');
                    let titre = '';
                    if (titleSpan) titre = (titleSpan.getAttribute('title') || titleSpan.textContent || '').trim();
                    if (!titre) titre = (container.querySelector('h2')?.textContent || '').trim();
                    // Company
                    const compEl = container.querySelector('[data-testid="company-name"], span[data-testid="company-name"], [class*="companyName"]');
                    const entreprise = (compEl ? compEl.textContent : '').trim();
                    // Location
                    const locEl = container.querySelector('[data-testid="text-location"], [data-testid="job-location"], [class*="companyLocation"]');
                    const ville = (locEl ? locEl.textContent : '').trim();
                    // Snippet
                    const descEl = container.querySelector('[class*="job-snippet"], [class*="snippet"], ul li, .underShelfFooter');
                    const description = (descEl ? descEl.textContent : '').trim();
                    out.push({jk, titre, entreprise, ville, description});
                });
                return out;
            }
        """)

        for j in jobs[:max_results]:
            jk = j.get("jk")
            if not jk:
                continue
            offers.append(JobOffer(
                titre=j.get("titre") or query,
                entreprise=j.get("entreprise") or "Inconnue",
                description=(j.get("description") or "")[:1500],
                ville=j.get("ville") or "Non precise",
                url=f"https://fr.indeed.com/viewjob?jk={jk}",
                type_contrat="CDI",
                source="indeed",
            ))
    except Exception as e:
        log.warning(f"Indeed playwright '{query}': {e}")

    return offers


def scrape() -> list[JobOffer]:
    """Entry point used by main.py."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.warning("Indeed playwright: playwright python package not installed")
        return []

    all_offers: list[JobOffer] = []
    seen_urls: set[str] = set()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 800},
                locale="fr-FR",
            )
            page = context.new_page()

            for q in SEARCH_QUERIES:
                offers = _scrape_one_query(page, q)
                for o in offers:
                    key = o.url.strip().rstrip("/").lower()
                    if key in seen_urls:
                        continue
                    seen_urls.add(key)
                    all_offers.append(o)
                time.sleep(random.uniform(1.5, 2.5))

            browser.close()
    except Exception as e:
        log.error(f"Indeed playwright scrape failed: {e}")

    log.info(f"Indeed (playwright): {len(all_offers)} offres uniques")
    return all_offers
