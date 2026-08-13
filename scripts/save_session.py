"""
Sauvegarde l'état de session (cookies + localStorage) du navigateur de travail
piloté via CDP, pour ne plus jamais avoir à se reconnecter aux sites.

Deux mécanismes complémentaires (ceinture + bretelles) :
  1. Le profil Chrome persistant `.chromium-notion-setup/` conserve déjà TOUS
     les logins tant qu'on relance le navigateur avec le même --user-data-dir.
  2. Ce script exporte en plus un `storage_state` JSON portable dans `.auth/`,
     qu'on peut réinjecter dans n'importe quel contexte Playwright.

Usage :
    # navigateur lancé avec --remote-debugging-port=9222
    .venv/bin/python scripts/save_session.py            # sauve tout
    .venv/bin/python scripts/save_session.py francetravail   # nom du snapshot

Les fichiers de session sont GITIGNORÉS (cookies = secrets, jamais commités).
"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
AUTH_DIR = ROOT / ".auth"
CDP_URL = "http://localhost:9222"


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "session"
    AUTH_DIR.mkdir(exist_ok=True)
    out = AUTH_DIR / f"{name}.json"
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp(CDP_URL)
        ctx = b.contexts[0]
        state = ctx.storage_state(path=str(out))
        n_cookies = len(state.get("cookies", []))
        domains = sorted({c["domain"].lstrip(".") for c in state.get("cookies", [])})
        print(f"Session sauvegardée -> {out}")
        print(f"  {n_cookies} cookies sur {len(domains)} domaines")
        for d in domains:
            print(f"   - {d}")


if __name__ == "__main__":
    main()
