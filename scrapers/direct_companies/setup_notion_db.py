"""Crée la DB Notion dédiée "Direct-scrape" et écrit l'ID dans .env.

Stratégie :
    1. Cherche la parent page commune des DBs existantes via Notion API.
    2. Crée la nouvelle DB enfant avec le schéma adapté (Entreprise/Poste/Ville/
       Domain/Apply Method/URL/Statut/Notes/Date scrape).
    3. Persiste NOTION_DIRECT_DB_ID dans .env.

Idempotent : re-run = no-op si DB déjà créée (lit .env).
"""
from __future__ import annotations
import os
import re
from pathlib import Path

import requests
from dotenv import load_dotenv, set_key

load_dotenv()

NOTION_API = "https://api.notion.com/v1"
ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
DB_TITLE = "Direct-Scrape Alternance IA"


def _h() -> dict:
    return {
        "Authorization": f"Bearer {os.environ['NOTION_API_KEY']}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }


def _find_parent_page() -> str:
    """Trouve l'ID de la page parente d'une DB existante (Pipeline)."""
    pipeline_db = os.environ.get("NOTION_PIPELINE_DB_ID") or os.environ["NOTION_DATABASE_ID"]
    r = requests.get(f"{NOTION_API}/databases/{pipeline_db}", headers=_h(), timeout=15)
    r.raise_for_status()
    parent = r.json().get("parent", {})
    if parent.get("type") == "page_id":
        return parent["page_id"]
    if parent.get("type") == "workspace":
        raise RuntimeError(
            "DB Pipeline est au workspace root — impossible de créer une sous-DB sans parent page.\n"
            "Crée une page Notion à la main, partage-la avec l'intégration, et donne moi son ID via\n"
            "  NOTION_DIRECT_PARENT_PAGE_ID=<id> dans .env"
        )
    raise RuntimeError(f"Parent inattendu: {parent}")


def _create_db(parent_page_id: str) -> str:
    body = {
        "parent": {"type": "page_id", "page_id": parent_page_id},
        "title": [{"type": "text", "text": {"content": DB_TITLE}}],
        "properties": {
            "Entreprise": {"title": {}},
            "Poste": {"rich_text": {}},
            "Ville": {"rich_text": {}},
            "Domain": {"url": {}},
            "URL offre": {"url": {}},
            "Apply Method": {"select": {"options": [
                {"name": "form", "color": "blue"},
                {"name": "email", "color": "green"},
                {"name": "lien externe", "color": "purple"},
                {"name": "inconnue", "color": "gray"},
            ]}},
            "Statut": {"select": {"options": [
                {"name": "À postuler", "color": "yellow"},
                {"name": "Postulée", "color": "green"},
                {"name": "Faisable à la main", "color": "orange"},
                {"name": "Impossible", "color": "red"},
                {"name": "Plus dispo", "color": "gray"},
            ]}},
            "NAF": {"rich_text": {}},
            "Effectif": {"rich_text": {}},
            "Date scrape": {"date": {}},
            "Notes": {"rich_text": {}},
        },
    }
    r = requests.post(f"{NOTION_API}/databases", headers=_h(), json=body, timeout=20)
    r.raise_for_status()
    return r.json()["id"]


def _persist_env(db_id: str) -> None:
    if not ENV_PATH.exists():
        ENV_PATH.write_text(f"NOTION_DIRECT_DB_ID={db_id}\n", encoding="utf-8")
        return
    txt = ENV_PATH.read_text(encoding="utf-8")
    if "NOTION_DIRECT_DB_ID=" in txt:
        txt = re.sub(r"NOTION_DIRECT_DB_ID=.*", f"NOTION_DIRECT_DB_ID={db_id}", txt)
    else:
        if not txt.endswith("\n"): txt += "\n"
        txt += f"NOTION_DIRECT_DB_ID={db_id}\n"
    ENV_PATH.write_text(txt, encoding="utf-8")


def main() -> int:
    existing = os.environ.get("NOTION_DIRECT_DB_ID", "").strip()
    if existing:
        print(f"DB déjà configurée : {existing}")
        return 0

    forced_parent = os.environ.get("NOTION_DIRECT_PARENT_PAGE_ID", "").strip()
    parent_page = forced_parent or _find_parent_page()
    print(f"Parent page Notion : {parent_page}")

    db_id = _create_db(parent_page)
    _persist_env(db_id)
    print(f"OK DB '{DB_TITLE}' creee : {db_id}")
    print(f"  Sauvegardé dans {ENV_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
