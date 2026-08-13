"""
Crée une nouvelle DB Notion "Pipeline" avec le même schéma que la DB actuelle
(qui devient "Archive Postulées").

Usage :
    python scripts/notion_create_pipeline_db.py            # création réelle
    python scripts/notion_create_pipeline_db.py --dry-run  # preview schéma
"""

from __future__ import annotations

import argparse
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, ".")

from dotenv import load_dotenv
load_dotenv()

import requests

NOTION_API_KEY = os.environ["NOTION_API_KEY"]
NOTION_DATABASE_ID = os.environ["NOTION_DATABASE_ID"]
HEADERS = {
    "Authorization": f"Bearer {NOTION_API_KEY}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}


def fetch_db() -> dict:
    r = requests.get(
        f"https://api.notion.com/v1/databases/{NOTION_DATABASE_ID}",
        headers=HEADERS, timeout=30,
    )
    r.raise_for_status()
    return r.json()


def _clean_property(prop: dict) -> dict | None:
    """Convert a fetched property definition into a create-database payload entry.

    Notion API renvoie des props avec champs en lecture seule (id, name).
    Pour la création, on garde uniquement la définition du type.
    """
    t = prop.get("type")
    if not t:
        return None
    # Champs supportés (lecture/écriture)
    if t == "title":
        return {"title": {}}
    if t == "rich_text":
        return {"rich_text": {}}
    if t == "url":
        return {"url": {}}
    if t == "email":
        return {"email": {}}
    if t == "phone_number":
        return {"phone_number": {}}
    if t == "number":
        return {"number": prop.get("number", {"format": "number"})}
    if t == "checkbox":
        return {"checkbox": {}}
    if t == "date":
        return {"date": {}}
    if t == "select":
        opts = prop.get("select", {}).get("options", [])
        return {"select": {"options": [{"name": o["name"], "color": o.get("color", "default")} for o in opts]}}
    if t == "multi_select":
        opts = prop.get("multi_select", {}).get("options", [])
        return {"multi_select": {"options": [{"name": o["name"], "color": o.get("color", "default")} for o in opts]}}
    if t == "created_time":
        return {"created_time": {}}
    if t == "last_edited_time":
        return {"last_edited_time": {}}
    if t == "files":
        return {"files": {}}
    if t == "people":
        return {"people": {}}
    # Skip relations / rollups / formulas (need extra config)
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--title", default="Pipeline Alternance — À postuler",
                        help="Title of the new database")
    args = parser.parse_args()

    db = fetch_db()
    parent = db.get("parent", {})
    print(f"DB actuelle : {db.get('title', [{}])[0].get('plain_text', '?')}")
    print(f"Parent : type={parent.get('type')}, id={parent.get('page_id') or parent.get('workspace')}")

    # Build properties for the new DB (same schema)
    props_in = db.get("properties", {})
    new_props: dict = {}
    skipped: list[str] = []
    for name, prop in props_in.items():
        cleaned = _clean_property(prop)
        if cleaned is None:
            skipped.append(f"{name} ({prop.get('type')})")
            continue
        new_props[name] = cleaned

    print(f"\nProperties: {len(new_props)} clonées, {len(skipped)} skip ({', '.join(skipped) if skipped else 'none'})")

    if parent.get("type") != "page_id":
        print(f"\nERR: La DB actuelle n'a pas de parent page (type={parent.get('type')}). ")
        print("Pour créer une nouvelle DB via l'API, la parent doit être une page.")
        print("Solution : ouvre Notion, crée la DB manuellement à côté de l'actuelle, puis donne-moi son ID.")
        sys.exit(1)

    parent_page_id = parent["page_id"]
    payload = {
        "parent": {"type": "page_id", "page_id": parent_page_id},
        "title": [{"type": "text", "text": {"content": args.title}}],
        "properties": new_props,
    }

    if args.dry_run:
        print("\nDRY RUN — payload qui serait envoyé :")
        print(f"  Parent page: {parent_page_id}")
        print(f"  Title: {args.title}")
        print(f"  Properties: {list(new_props.keys())}")
        return

    r = requests.post(
        "https://api.notion.com/v1/databases",
        headers=HEADERS, json=payload, timeout=30,
    )
    if r.status_code != 200:
        print(f"\nERR: {r.status_code} {r.text[:500]}")
        sys.exit(1)
    new_db = r.json()
    new_id = new_db["id"]
    print(f"\nOK — nouvelle DB créée : {new_id}")
    print(f"URL : {new_db.get('url', '')}")
    print(f"\nAjoute ce qui suit dans .env :")
    print(f"  NOTION_PIPELINE_DB_ID={new_id.replace('-', '')}")
    print(f"  # NOTION_DATABASE_ID reste = {NOTION_DATABASE_ID} (= Archive Postulées)")


if __name__ == "__main__":
    main()
