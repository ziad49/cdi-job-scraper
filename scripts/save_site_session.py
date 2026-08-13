"""
Sauvegarde la session d'un site précis (cookies + origin storage) depuis le
navigateur de travail piloté via CDP, au format storage_state Playwright
attendu par le projet : `spotter/auth/{site}.json`.

Usage :
    .venv/bin/python scripts/save_site_session.py wttj
    .venv/bin/python scripts/save_site_session.py linkedin

Le navigateur doit tourner avec --remote-debugging-port=9222 et être loggé
sur le site. On filtre les cookies sur le domaine du site (depuis le catalogue
services.auth_store.KNOWN_SITES) pour ne garder que ce qui le concerne.
Fichiers GITIGNORÉS (cookies = secrets).
"""
import json
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from services.auth_store import KNOWN_SITES  # noqa: E402

CDP_URL = "http://localhost:9222"
OUT_DIR = ROOT / "spotter" / "auth"


def main():
    if len(sys.argv) < 2:
        print("usage: save_site_session.py <site>")
        print("sites:", ", ".join(KNOWN_SITES))
        sys.exit(1)
    site = sys.argv[1]
    meta = KNOWN_SITES.get(site, {})
    domain = meta.get("domain", site)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{site}.json"

    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp(CDP_URL)
        ctx = b.contexts[0]
        state = ctx.storage_state()
        cookies = [c for c in state.get("cookies", []) if domain in c.get("domain", "")]
        origins = [o for o in state.get("origins", []) if domain in o.get("origin", "")]
        filtered = {"cookies": cookies, "origins": origins}
        out.write_text(json.dumps(filtered, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[{site}] session sauvegardée -> {out}  ({len(cookies)} cookies domaine '{domain}')")
        if not cookies:
            print(f"[{site}] ⚠ aucun cookie pour '{domain}' — es-tu bien loggé sur ce site ?")


if __name__ == "__main__":
    main()
