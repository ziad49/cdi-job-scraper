import random
import re
import time

import requests
from bs4 import BeautifulSoup

import config
from models.job_offer import JobOffer
from services.offer_description import fetch_offer_description
from utils.logger import get_logger
from utils.result_pool import round_robin_unique

log = get_logger(__name__)

BASE_URL = "https://www.hellowork.com/fr-fr/emploi/recherche.html"

SEARCH_QUERIES = config.SEARCH_KEYWORDS  # piloté par .env (SEARCH_KEYWORDS)

# Push the configured geographic zone into HelloWork. The central geo filter
# still validates every parsed offer, so a broad/ambiguous location cannot leak.
SEARCH_LOCATIONS = ["Paris", "Hauts-de-Seine", "Seine-Saint-Denis", "Val-de-Marne"]


def _get_headers() -> dict:
    return {
        "User-Agent": random.choice(config.USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Referer": "https://www.hellowork.com/",
        "DNT": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
    }


def _fetch_description(session: requests.Session, url: str) -> str:
    """Fetch the actual job description from the detail page."""
    try:
        resp = session.get(url, timeout=10)
        if resp.status_code != 200:
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        # HelloWork uses various selectors for description
        desc_el = (
            soup.select_one('[data-testid="job-description"]')
            or soup.select_one(".job-description")
            or soup.select_one('div[class*="description"]')
            or soup.select_one("article")
        )
        if desc_el:
            return desc_el.get_text(separator=" ", strip=True)[:3000]
        return ""
    except Exception:
        return ""


def _search_hellowork(
    query: str,
    location: str = "Paris",
    page: int = 1,
    max_results: int = 50,
) -> list[JobOffer]:
    """Scrape HelloWork search results pour une (query, location)."""
    offers = []

    params = {
        "k": query,
        "l": location,
        "c": "CDI",  # filtre contrat type
        "p": page,
    }

    try:
        session = requests.Session()
        session.headers.update(_get_headers())

        resp = session.get(BASE_URL, params=params, timeout=15)

        if resp.status_code != 200:
            raise RuntimeError(
                f"HelloWork HTTP {resp.status_code} for '{query}': {resp.text[:200]}"
            )

        soup = BeautifulSoup(resp.text, "html.parser")

        # HelloWork job links follow /fr-fr/emplois/XXXXXXXX.html pattern
        job_links = soup.select('a[href*="/fr-fr/emplois/"]')

        if not job_links:
            # Try broader pattern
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
                    href = f"https://www.hellowork.com{href}"

                # Deduplicate by href
                if href in seen_hrefs:
                    continue
                seen_hrefs.add(href)

                # Walk up to find the containing list item
                card = link
                parent = link.parent
                for _ in range(10):
                    if parent and parent.name == "li":
                        card = parent
                        break
                    if parent:
                        parent = parent.parent

                # Extract from hidden input fields (most reliable)
                title_input = card.select_one('input[name="title"]')
                company_input = card.select_one('input[name="company"]')

                titre = title_input.get("value", "") if title_input else ""
                entreprise = (
                    company_input.get("value", "") if company_input else "Inconnue"
                )

                if not titre:
                    # Fallback: try link text
                    titre = link.get_text(strip=True)

                if not titre or len(titre) < 3:
                    continue

                # Extract location and other info from text content
                ville = "Non precis\u00e9"
                type_contrat = "CDI"
                duree = None

                text_parts = card.get_text(separator="\n", strip=True).split("\n")
                lines = [part.strip() for part in text_parts if part.strip()]

                for line in lines:
                    # Location patterns like "Paris - 75", "Lyon - 69"
                    if re.search(r"[\w-]+\s*-\s*\d{2,3}\s*$", line):
                        ville = line
                    # Duration pattern like "24 mois", "12 mois"
                    elif (
                        re.search(r"\d+\s*mois", line.lower())
                        and "il y a" not in line.lower()
                    ):
                        duree = line

                description = f"Offre HelloWork: {titre}"

                offer = JobOffer(
                    titre=titre,
                    entreprise=entreprise,
                    description=description,
                    ville=ville,
                    url=href,
                    type_contrat=type_contrat,
                    source="hellowork",
                    duree=duree,
                )
                offers.append(offer)
                time.sleep(random.uniform(0.3, 0.8))  # Rate limit detail fetches

            except Exception as e:
                log.warning(f"HelloWork: Erreur parsing card: {e}")
                continue

    except requests.RequestException as e:
        raise RuntimeError(f"HelloWork scrape '{query}'@'{location}': {e}") from e

    return offers


def scrape() -> list[JobOffer]:
    """Scrape HelloWork pour toutes (query × location)."""
    log.info(f"HelloWork: Debut du scraping ({len(SEARCH_QUERIES)} queries × {len(SEARCH_LOCATIONS)} locations)")
    buckets: list[list[JobOffer]] = []
    request_errors: list[str] = []

    for page in range(1, config.SEARCH_PAGES_PER_QUERY + 1):
        for query in SEARCH_QUERIES:
            for location in SEARCH_LOCATIONS:
                try:
                    offers = _search_hellowork(
                        query,
                        location=location,
                        page=page,
                        max_results=config.SEARCH_RESULTS_PER_PAGE,
                    )
                except Exception as exc:
                    request_errors.append(str(exc))
                    if len(request_errors) >= 2:
                        raise RuntimeError("; ".join(request_errors[-2:])) from exc
                    continue

                buckets.append(offers)
                if offers:
                    log.debug(
                        f"HelloWork: '{query}'@'{location}' p{page} = "
                        f"{len(offers)} résultats"
                    )

                time.sleep(random.uniform(0.1, 0.3))

    all_offers = round_robin_unique(
        buckets,
        config.MAX_OFFERS_PER_SOURCE,
        key=lambda offer: offer.url.lower(),
    )

    from services.geo_filter import is_in_zone

    for offer in all_offers:
        if not is_in_zone(offer.ville):
            continue
        description = fetch_offer_description(
            offer.url, title=offer.titre, company=offer.entreprise
        )
        if description:
            offer.description = description
        time.sleep(random.uniform(0.1, 0.2))

    log.info(f"HelloWork: {len(all_offers)} offres uniques trouvees")
    return all_offers[: config.MAX_OFFERS_PER_SOURCE]
