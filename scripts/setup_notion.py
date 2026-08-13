"""
Configuration automatique de la base Notion pour le bot d'alternance.

Ce script :
1. Lance Chromium visible (Playwright) — tu vois tout ce qui se passe
2. Ouvre notion.so → tu te connectes UNE seule fois (session persiste pour les prochains runs)
3. Tu crées une page "Bot Alternance" + tu la partages avec l'intégration "Alternance Bot"
4. Tu appuies sur ENTRÉE dans le terminal
5. Le script crée la database "Offres" avec le schéma complet via l'API Notion
6. Le script écrit NOTION_DATABASE_ID dans .env automatiquement

Usage :
    py scripts/setup_notion.py
"""
import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv, set_key
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
CHROMIUM_DATA = ROOT / ".chromium-notion-setup"

load_dotenv(ENV_PATH)
NOTION_API_KEY = (os.environ.get("NOTION_API_KEY") or "").strip()
if not NOTION_API_KEY:
    print("ERREUR: NOTION_API_KEY absent du .env", file=sys.stderr)
    sys.exit(1)

NOTION_API = "https://api.notion.com/v1"
HEADERS = {
    "Authorization": f"Bearer {NOTION_API_KEY}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}

PAGE_NAME = "Bot Alternance"


def find_shared_page(name=PAGE_NAME):
    """Trouve une page partagee avec l'integration Alternance Bot, par nom."""
    r = requests.post(
        f"{NOTION_API}/search",
        headers=HEADERS,
        json={"query": name, "filter": {"property": "object", "value": "page"}},
        timeout=30,
    )
    r.raise_for_status()
    for page in r.json().get("results", []):
        props = page.get("properties", {}) or {}
        title_prop = props.get("title", {}) or props.get("Name", {})
        title_parts = title_prop.get("title", []) if isinstance(title_prop, dict) else []
        if not title_parts:
            continue
        title = "".join(p.get("plain_text", "") for p in title_parts).strip()
        if title.lower() == name.lower():
            return page["id"], page.get("url", "")
    return None, None


def create_database(parent_page_id):
    """Cree la database 'Offres' dans la page parent avec le schema complet."""
    body = {
        "parent": {"type": "page_id", "page_id": parent_page_id},
        "title": [{"type": "text", "text": {"content": "Offres"}}],
        "properties": {
            "Entreprise": {"title": {}},
            "Poste": {"rich_text": {}},
            "Ville": {"rich_text": {}},
            "Link": {"url": {}},
            "Statut": {
                "select": {
                    "options": [
                        {"name": "A postuler", "color": "blue"},
                        {"name": "Postulee", "color": "yellow"},
                        {"name": "Entretien", "color": "orange"},
                        {"name": "Refusee", "color": "red"},
                        {"name": "Acceptee", "color": "green"},
                        {"name": "Plus disponible", "color": "gray"},
                    ]
                }
            },
            "Type de contrat": {
                "select": {
                    "options": [
                        {"name": "Alternance", "color": "default"},
                        {"name": "Contrat d'apprentissage", "color": "purple"},
                        {"name": "Contrat de professionnalisation", "color": "pink"},
                    ]
                }
            },
            "Notes": {"rich_text": {}},
            "Contact": {"rich_text": {}},
        },
    }
    # Update Statut options to use accents (Notion API accepts unicode after creation)
    body["properties"]["Statut"]["select"]["options"] = [
        {"name": "À postuler", "color": "blue"},
        {"name": "Postulée", "color": "yellow"},
        {"name": "Entretien", "color": "orange"},
        {"name": "Refusée", "color": "red"},
        {"name": "Acceptée", "color": "green"},
        {"name": "Plus disponible", "color": "gray"},
    ]
    r = requests.post(f"{NOTION_API}/databases", headers=HEADERS, json=body, timeout=30)
    if r.status_code >= 300:
        print(f"ERREUR API Notion: {r.status_code}", file=sys.stderr)
        print(r.text, file=sys.stderr)
        r.raise_for_status()
    return r.json()


def main():
    CHROMIUM_DATA.mkdir(exist_ok=True)
    print("=" * 70)
    print("Configuration automatique de la base Notion")
    print("=" * 70)
    print()

    # Already done ? Check existing database in .env.
    existing_db_id = (os.environ.get("NOTION_DATABASE_ID") or "").strip()
    force = "--force" in sys.argv
    if existing_db_id and not force:
        print(f"NOTION_DATABASE_ID deja defini dans .env: {existing_db_id}")
        print("Pour le re-creer, relance avec : py scripts/setup_notion.py --force")
        sys.exit(0)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(CHROMIUM_DATA),
            headless=False,
            viewport={"width": 1280, "height": 800},
        )
        page = context.pages[0] if context.pages else context.new_page()

        print(">>> Ouverture de Notion dans Chromium...")
        try:
            page.goto("https://www.notion.so/login", wait_until="domcontentloaded", timeout=30000)
        except Exception as exc:
            print(f"Avertissement chargement page: {exc}")

        print()
        print("=" * 70)
        print("ETAPES A FAIRE DANS LA FENETRE CHROMIUM QUI S'EST OUVERTE :")
        print("=" * 70)
        print()
        print("  1. Connecte-toi a Notion (si pas deja fait)")
        print(f"  2. Cree une page nommee EXACTEMENT '{PAGE_NAME}'")
        print("     Sidebar gauche -> '+ Nouvelle page' -> tape le titre")
        print("  3. Sur cette nouvelle page, clique sur '...' (3 points en haut a droite)")
        print("     -> 'Connexions' -> '+ Ajouter des connexions'")
        print("     -> tape 'Alternance Bot' -> clique le resultat -> Confirmer")
        print()
        print("Le script va detecter automatiquement quand la page est prete (polling toutes les 5s).")
        print("Pas besoin d'appuyer sur ENTREE.")
        print()

        # Poll API every 5s for up to 15 minutes
        print(">>> Polling de l'API Notion (timeout 15 min)...")
        page_id = None
        page_url = ""
        max_attempts = 180  # 180 * 5s = 15 min
        for attempt in range(max_attempts):
            page_id, page_url = find_shared_page()
            if page_id:
                break
            if attempt % 6 == 0:  # log toutes les 30s
                elapsed_s = attempt * 5
                print(f"    [{elapsed_s}s] Page '{PAGE_NAME}' partagee non encore detectee...")
            time.sleep(5)

        if not page_id:
            print()
            print(f"TIMEOUT : page '{PAGE_NAME}' non trouvee apres 15 min.")
            print("Verifie que :")
            print("  - La page est nommee EXACTEMENT 'Bot Alternance'")
            print("  - Tu as clique '+ Ajouter des connexions' -> 'Alternance Bot' -> Confirmer")
            print("Relance le script apres correction.")
            context.close()
            sys.exit(1)

        print(f"    OK ! Page trouvee : {page_id}")
        print()

        # Create the database via API
        print(">>> Creation de la base de donnees 'Offres' avec le schema complet...")
        print("    Colonnes : Entreprise, Poste, Ville, Link, Statut, Type de contrat, Notes, Contact")
        print("    Statut : A postuler, Postulee, Entretien, Refusee, Acceptee, Plus disponible")
        print("    Type de contrat : Alternance, Contrat d'apprentissage, Contrat de professionnalisation")
        db = create_database(page_id)
        db_id_clean = db["id"].replace("-", "")
        db_url = db.get("url", "")
        print(f"    OK ! Database creee.")
        print(f"    ID : {db_id_clean}")
        print(f"    URL : {db_url}")
        print()

        # Write to .env
        print(">>> Ecriture de NOTION_DATABASE_ID dans .env...")
        set_key(str(ENV_PATH), "NOTION_DATABASE_ID", db_id_clean, quote_mode="never")
        print(f"    OK !")
        print()

        # Open the new DB in the browser to confirm
        if db_url:
            try:
                page.goto(db_url, wait_until="domcontentloaded", timeout=20000)
                print("La nouvelle base est ouverte dans Chromium pour verification visuelle.")
            except Exception:
                pass
        print()
        print("=" * 70)
        print("OK ! Configuration Notion terminee.")
        print("=" * 70)
        print("Chromium reste ouvert 60s pour que tu puisses voir la nouvelle base...")
        time.sleep(60)
        context.close()

    print()
    print("Tu peux maintenant passer a l'etape A2 (Gmail App Password).")


if __name__ == "__main__":
    main()
