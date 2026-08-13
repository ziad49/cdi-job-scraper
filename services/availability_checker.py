"""
Check if job offers marked 'À postuler' in Notion are still available online.
Updates unavailable offers to 'Plus dispo' status.
"""

import random
import time

import requests

import config
from services import notion_client
from utils.logger import get_logger

log = get_logger(__name__)

# HTTP status codes that indicate the offer is gone.
# 2026-05-24: retiré 403 — c'est souvent anti-bot, pas une offre supprimée.
# On préfère laisser l'offre "À postuler" et retenter via Patchright que faux-marquer "Plus dispo".
GONE_STATUS_CODES = {404, 410}

# Known redirect patterns that indicate an expired offer
EXPIRED_URL_PATTERNS = [
    "/offre-introuvable",
    "/expired",
    "/not-found",
    "/404",
    "offre-supprimee",
    "cette-offre-n-est-plus-disponible",
]


def _is_offer_available(url: str) -> bool:
    """Check if a job offer URL is still accessible."""
    headers = {
        "User-Agent": random.choice(config.USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=15, allow_redirects=True)

        if resp.status_code in GONE_STATUS_CODES:
            return False

        # Check if redirected to an "expired" page
        final_url = resp.url.lower()
        for pattern in EXPIRED_URL_PATTERNS:
            if pattern in final_url:
                return False

        # Some sites return 200 but with a "this offer no longer exists" page
        if resp.status_code == 200:
            content_lower = resp.text[:5000].lower()
            expired_markers = [
                "cette offre n'est plus disponible",
                "cette offre a expiré",
                "annonce expirée",
                "offre expirée",
                "this job is no longer available",
                "offre introuvable",
                "l'offre n'existe plus",
                "offre n'est plus en ligne",
                "offre a été supprimée",
                "offre supprimée",
                "page introuvable",
                # 2026-05-24: WTTJ et autres sites retournent 200 + <title>Erreur 404</title>
                "erreur 404",
                "error 404",
                "404 - not found",
                "page not found",
                "désolé, la page que vous cherchez",
                "désolée, cette offre",
                "no longer accepting applications",
            ]
            for marker in expired_markers:
                if marker in content_lower:
                    return False

        return True

    except requests.RequestException as e:
        # Network errors: don't mark as unavailable, could be transient
        log.warning(f"Erreur réseau pour {url}: {e}")
        return True  # Assume available on network error


def check_offers_availability(dry_run: bool = False) -> dict:
    """
    Check all 'À postuler' offers and update unavailable ones.
    Returns stats dict.
    """
    offers = notion_client.query_offers_by_status("À postuler")

    if not offers:
        log.info("Aucune offre 'À postuler' à vérifier")
        return {"checked": 0, "unavailable": 0, "updated": 0}

    log.info(f"Vérification de {len(offers)} offres 'À postuler'...")

    total = len(offers)
    unavailable = []
    for i, offer in enumerate(offers, 1):
        print(f"\r  [{i}/{total}] Vérification en cours... ({len(unavailable)} expirées)", end="", flush=True)
        available = _is_offer_available(offer["url"])
        if not available:
            unavailable.append(offer)
            print(f"\r  [{i}/{total}] [EXPIRÉ] {offer['entreprise']} - {offer['poste']}")

        # Rate limiting
        if i < total:
            time.sleep(random.uniform(0.5, 1.5))
    print()  # New line after progress

    log.info(f"Résultat: {len(unavailable)}/{len(offers)} offres plus disponibles")

    updated = 0
    if unavailable:
        if dry_run:
            log.info("DRY RUN: Offres qui seraient marquées 'Plus dispo':")
            for o in unavailable:
                log.info(f"  - {o['entreprise']} - {o['poste']} ({o['url']})")
            updated = len(unavailable)
        else:
            for o in unavailable:
                if notion_client.update_offer_status(o["page_id"], "Plus dispo"):
                    updated += 1
                    log.info(f"  [MAJ] {o['entreprise']} - {o['poste']} → Plus dispo")
                time.sleep(0.35)  # Notion rate limit

    return {
        "checked": len(offers),
        "unavailable": len(unavailable),
        "updated": updated,
    }
