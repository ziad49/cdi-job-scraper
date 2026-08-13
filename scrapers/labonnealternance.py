"""
Scraper La Bonne Alternance — API v3 (api.apprentissage.beta.gouv.fr)
Nécessite un token JWT obtenu via le portail (gratuit).

Token stocké dans .env : LBA_API_TOKEN
"""
import os
import time

import requests

import config
from models.job_offer import JobOffer
from utils.logger import get_logger

log = get_logger(__name__)

API_BASE = "https://api.apprentissage.beta.gouv.fr/api"

# ROME codes liés IA / Data / Dev
ROME_CODES = [
    "M1805",  # Etudes et developpement informatique (Data Scientist, Dev IA)
    "M1802",  # Expertise / support SI (Data Engineer)
    "M1403",  # Etudes prospectives socio-economiques (Data Analyst)
    "M1811",  # Consultant et assistante informatique
    "H1206",  # R&D scientifique
]

# Major French cities (lat, lon) — radius par ville
SEARCH_LOCATIONS = [
    {"name": "Paris",      "lat": 48.8566, "lon": 2.3522},
    {"name": "Lyon",       "lat": 45.7640, "lon": 4.8357},
    {"name": "Toulouse",   "lat": 43.6047, "lon": 1.4442},
    {"name": "Marseille",  "lat": 43.2965, "lon": 5.3698},
    {"name": "Bordeaux",   "lat": 44.8378, "lon": -0.5792},
    {"name": "Nantes",     "lat": 47.2184, "lon": -1.5536},
    {"name": "Lille",      "lat": 50.6292, "lon": 3.0573},
    {"name": "Strasbourg", "lat": 48.5734, "lon": 7.7521},
    {"name": "Nice",       "lat": 43.7102, "lon": 7.2620},
    {"name": "Rennes",     "lat": 48.1173, "lon": -1.6778},
]


def _get_headers() -> dict:
    token = os.environ.get("LBA_API_TOKEN", "") or getattr(config, "LBA_API_TOKEN", "")
    if not token:
        return {}
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "alternance-scraper-you/1.0",
    }


def _search_api(rome: str, lat: float = None, lon: float = None, radius: int = 50) -> list[JobOffer]:
    """Search LBA API v3. Si lat/lon None → scope national (toute la France)."""
    offers = []
    headers = _get_headers()
    if not headers:
        return []

    url = f"{API_BASE}/job/v1/search"
    params = {"romes": rome}
    if lat is not None and lon is not None:
        params["latitude"] = lat
        params["longitude"] = lon
        params["radius"] = radius

    try:
        resp = requests.get(url, params=params, headers=headers, timeout=30)
        if resp.status_code == 401:
            log.error(f"LBA: token invalide (401). Vérifie LBA_API_TOKEN dans .env")
            return []
        if resp.status_code == 404:
            # Fallback : tente un autre endpoint v3
            url2 = f"{API_BASE}/v1/jobs/search"
            resp = requests.get(url2, params=params, headers=headers, timeout=30)
        if resp.status_code != 200:
            log.warning(f"LBA HTTP {resp.status_code} for rome={rome} loc=({lat},{lon}): {resp.text[:200]}")
            return []

        data = resp.json()
        jobs = data.get("jobs", [])

        for job in jobs:
            try:
                offer_obj = job.get("offer", {}) or {}
                workplace = job.get("workplace", {}) or {}
                apply_obj = job.get("apply", {}) or {}
                contract = job.get("contract", {}) or {}

                titre = offer_obj.get("title", "Sans titre")
                entreprise = workplace.get("name") or workplace.get("legal_name") or "Inconnue"
                description = offer_obj.get("description", "")
                # Address (full) → extraire la ville
                address = (workplace.get("location") or {}).get("address", "")
                # Format: "<num> <rue> <CP> <VILLE>" — on prend les 2 derniers tokens
                ville = address
                if address:
                    parts = address.strip().split()
                    if len(parts) >= 2 and parts[-2].isdigit():
                        ville = parts[-1]
                    elif len(parts) >= 1:
                        ville = parts[-1]

                offer_url = apply_obj.get("url", "")
                if not offer_url:
                    continue

                # Contact = email préféré pour apply, sinon phone
                contact_str = apply_obj.get("email") or apply_obj.get("phone") or None

                date_debut = contract.get("start")
                if date_debut and len(str(date_debut)) > 10:
                    date_debut = str(date_debut)[:10]
                duree_months = contract.get("duration")
                duree = f"{duree_months} mois" if duree_months else None

                type_contrats = contract.get("type", []) or []
                type_contrat_str = "Alternance"
                if "Apprentissage" in type_contrats:
                    type_contrat_str = "Contrat d'apprentissage"
                elif "Professionnalisation" in type_contrats:
                    type_contrat_str = "Contrat de professionnalisation"

                offers.append(JobOffer(
                    titre=titre,
                    entreprise=entreprise,
                    description=description[:3000],
                    ville=ville,
                    url=offer_url,
                    type_contrat=type_contrat_str,
                    source="labonnealternance",
                    contact=contact_str,
                    date_debut=date_debut,
                    duree=duree,
                ))
            except Exception as e:
                log.warning(f"LBA parsing error: {e}")
    except requests.RequestException as e:
        log.warning(f"LBA request error: {e}")
    return offers


def scrape() -> list[JobOffer]:
    if not (os.environ.get("LBA_API_TOKEN", "") or getattr(config, "LBA_API_TOKEN", "")):
        log.info("LBA: LBA_API_TOKEN absent du .env — scraper désactivé")
        return []

    log.info(f"LBA: début scope NATIONAL ({len(ROME_CODES)} ROME codes)")
    all_offers: list[JobOffer] = []
    seen_urls: set[str] = set()

    # Scope national : pas de lat/lon → couvre toute la France
    for rome in ROME_CODES:
        for offer in _search_api(rome):
            key = offer.url.lower()
            if key not in seen_urls:
                seen_urls.add(key)
                all_offers.append(offer)
        time.sleep(0.4)
        if len(all_offers) >= config.MAX_OFFERS_PER_SOURCE:
            break

    log.info(f"LBA: {len(all_offers)} offres uniques (scope national)")
    return all_offers[: config.MAX_OFFERS_PER_SOURCE]
