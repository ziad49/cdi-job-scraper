"""Validation des URLs du Pipeline Notion — auto-marque 'Plus dispo' les 404.

Effectue une requête HEAD (suivie d'un GET fallback) sur chaque offre 'À postuler'
du Pipeline Notion. Si la page retourne 404 ou un titre 'Erreur 404', l'offre est
automatiquement archivée avec le statut 'Plus dispo'.

Usage:
    py -3 scripts/validate_pipeline_urls.py            # dry-run par défaut, print les actions
    py -3 scripts/validate_pipeline_urls.py --apply    # exécute les changements Notion
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time

import requests
from dotenv import load_dotenv

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, ".")
load_dotenv()

NOTION_API_KEY = os.environ["NOTION_API_KEY"]
PIPELINE_DB_ID = os.environ["NOTION_PIPELINE_DB_ID"]
NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_API_KEY}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}

# User-Agent humain pour éviter les blocages 403 anti-bot triviaux
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
HTTP_HEADERS = {"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8"}

# Domaines connus pour retourner 200 sur des URLs périmées (404 caché dans le HTML)
# → Pour ceux-ci on doit faire GET et check le titre
GET_REQUIRED_DOMAINS = (
    "welcometothejungle.com",
    "hellowork.com",
    "indeed.fr",
)

# Titre / texte indiquant un 404 même avec status 200
TITLE_404_PATTERNS = [
    re.compile(r"erreur\s*404", re.IGNORECASE),
    re.compile(r"page not found", re.IGNORECASE),
    re.compile(r"offre.*plus.*disponible", re.IGNORECASE),
    re.compile(r"this job is no longer", re.IGNORECASE),
    re.compile(r"offre expir[ée]", re.IGNORECASE),
]


def check_url(url: str, timeout: int = 12) -> tuple[bool, str]:
    """Returns (is_alive, reason)."""
    if not url or not url.startswith(("http://", "https://")):
        return False, "invalid_url"

    needs_get = any(d in url for d in GET_REQUIRED_DOMAINS)

    try:
        if needs_get:
            r = requests.get(url, headers=HTTP_HEADERS, timeout=timeout, allow_redirects=True)
        else:
            r = requests.head(url, headers=HTTP_HEADERS, timeout=timeout, allow_redirects=True)
            if r.status_code in (405, 403):
                # Le serveur refuse HEAD, on retry GET
                r = requests.get(url, headers=HTTP_HEADERS, timeout=timeout, allow_redirects=True)
    except requests.exceptions.RequestException as e:
        return True, f"network_err_{type(e).__name__}"  # Skip dans le doute

    if r.status_code == 404:
        return False, "http_404"
    if r.status_code == 410:
        return False, "http_410_gone"
    if r.status_code >= 500:
        return True, f"http_{r.status_code}_skip"  # Erreur serveur, on retry plus tard
    if r.status_code != 200:
        return True, f"http_{r.status_code}_skip"

    # Status 200 — check le titre pour les sites qui cachent les 404
    if needs_get and hasattr(r, "text"):
        html = r.text[:4000]  # premiers 4ko suffisent pour <title>
        title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        if title_match:
            title = title_match.group(1).strip()
            for pat in TITLE_404_PATTERNS:
                if pat.search(title):
                    return False, f"soft_404:{title[:60]}"

    return True, "ok"


def query_pipeline_a_postuler() -> list[dict]:
    """Retourne toutes les offres 'À postuler' avec page_id + url."""
    offers = []
    cursor = None
    while True:
        body = {
            "page_size": 100,
            "filter": {"property": "Statut", "select": {"equals": "À postuler"}},
        }
        if cursor:
            body["start_cursor"] = cursor
        r = requests.post(
            f"https://api.notion.com/v1/databases/{PIPELINE_DB_ID}/query",
            headers=NOTION_HEADERS, json=body, timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        for p in data.get("results", []):
            props = p.get("properties", {})
            ent = "".join(t.get("plain_text", "") for t in (props.get("Entreprise", {}).get("title") or []))
            url = (props.get("Link") or {}).get("url", "")
            poste = "".join(t.get("plain_text", "") for t in (props.get("Poste", {}).get("rich_text") or []))
            if url:
                offers.append({"page_id": p["id"], "entreprise": ent, "poste": poste, "url": url})
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return offers


def mark_plus_dispo(page_id: str) -> bool:
    r = requests.patch(
        f"https://api.notion.com/v1/pages/{page_id}",
        headers=NOTION_HEADERS,
        json={"properties": {"Statut": {"select": {"name": "Plus dispo"}}}},
        timeout=15,
    )
    return r.status_code == 200


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Applique les changements (sinon dry-run)")
    parser.add_argument("--delay", type=float, default=0.5, help="Délai entre requêtes (sec)")
    args = parser.parse_args()

    offers = query_pipeline_a_postuler()
    print(f"[VALIDATE] {len(offers)} offres À postuler à vérifier")
    print(f"[MODE] {'APPLY' if args.apply else 'DRY-RUN'} (delai {args.delay}s entre URLs)\n")

    dead = []
    alive = 0
    for i, o in enumerate(offers, 1):
        is_alive, reason = check_url(o["url"])
        marker = "OK " if is_alive else "404"
        print(f"  [{i:>3}/{len(offers)}] {marker}  {reason:35s}  {o['entreprise'][:25]:25s}  {o['poste'][:50]}")
        if not is_alive:
            dead.append((o, reason))
        else:
            alive += 1
        time.sleep(args.delay)

    print(f"\n[BILAN] {alive} alive, {len(dead)} dead")

    if not args.apply:
        print("\n[DRY-RUN] Pour appliquer: relance avec --apply")
        return

    print(f"\n[APPLY] Marquage 'Plus dispo' de {len(dead)} offres…")
    success = 0
    for o, reason in dead:
        if mark_plus_dispo(o["page_id"]):
            success += 1
            print(f"   OK  {o['entreprise'][:30]:30s}  ({reason})")
        else:
            print(f"   ERR {o['entreprise'][:30]:30s}  page_id={o['page_id']}")
    print(f"\n[DONE] {success}/{len(dead)} marquées 'Plus dispo'")


if __name__ == "__main__":
    main()
