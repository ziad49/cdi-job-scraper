"""
Déplacement d'une page Notion d'une DB à une autre.

Notion ne supporte pas de "move" natif entre DBs. On clone (properties + body
description) dans la DB cible puis on archive l'originale.

Cas d'usage principal : transition d'une offre du Pipeline vers Archive quand
elle passe en statut Postulée / En attente / Entretien / Refusée / Acceptée.
"""

from __future__ import annotations

import requests

import config
from services.offer_description import DESCRIPTION_HEADING
from services.notion_client import (
    _headers,
    _description_to_blocks,
    _read_page_description,
    NOTION_API_BASE,
)
from utils.logger import get_logger

log = get_logger(__name__)


def _read_properties(page_id: str) -> dict | None:
    """Read full page payload (props + parent)."""
    r = requests.get(f"{NOTION_API_BASE}/pages/{page_id}", headers=_headers(), timeout=30)
    if r.status_code != 200:
        log.warning(f"Notion move: lecture page {page_id} failed: {r.status_code}")
        return None
    return r.json()


def _clone_properties_for_create(props: dict, new_status: str | None) -> dict:
    """Take a Notion-fetched properties dict and produce a clean payload-ready dict.

    Strips read-only fields (id, created_time, etc.) and keeps only the
    writable type-specific value. The 'Date' column is overwritten with
    today's date (= application date) if new_status is set.
    """
    from datetime import date as _date_cls

    out: dict = {}
    for name, prop in props.items():
        t = prop.get("type")
        if not t:
            continue
        val = prop.get(t)
        if val is None:
            continue
        if t == "title":
            out[name] = {"title": [{"text": {"content": "".join(rt.get("plain_text", "") for rt in val)[:2000]}}]}
        elif t == "rich_text":
            text = "".join(rt.get("plain_text", "") for rt in val)
            if text:
                out[name] = {"rich_text": [{"text": {"content": text[:2000]}}]}
        elif t == "url":
            if val:
                out[name] = {"url": val}
        elif t == "email":
            if val:
                out[name] = {"email": val}
        elif t == "phone_number":
            if val:
                out[name] = {"phone_number": val}
        elif t == "number":
            if val is not None:
                out[name] = {"number": val}
        elif t == "checkbox":
            out[name] = {"checkbox": bool(val)}
        elif t == "date":
            # On préserve les autres dates ; "Date" sera écrasée ci-dessous si new_status
            if val:
                out[name] = {"date": val}
        elif t == "select":
            if val:
                out[name] = {"select": {"name": val.get("name")}}
        elif t == "multi_select":
            if val:
                out[name] = {"multi_select": [{"name": v["name"]} for v in val]}
        # Skip read-only / unsupported : files, people, formula, relation, rollup

    # Override status + Date if requested (date postulage)
    if new_status:
        out["Statut"] = {"select": {"name": new_status}}
        out["Date"] = {"date": {"start": _date_cls.today().isoformat()}}
    return out


def move_page_to_archive(
    page_id: str,
    *,
    new_status: str = "Postulée",
    target_db_id: str | None = None,
    source_db_id: str | None = None,
) -> str | None:
    """Clone a page from Pipeline DB → Archive DB, then archive the original.

    Returns the new page_id in the archive DB, or None on failure.
    Idempotent : if the page is already in the target DB, just updates its status.
    """
    target = target_db_id or config.NOTION_DATABASE_ID  # archive
    page = _read_properties(page_id)
    if page is None:
        return None

    parent = page.get("parent", {})
    current_db = parent.get("database_id", "").replace("-", "")
    if current_db == target.replace("-", ""):
        # Déjà dans archive DB → update statut + Date (= date postulage)
        from datetime import date as _date_cls
        today = _date_cls.today().isoformat()
        try:
            requests.patch(
                f"{NOTION_API_BASE}/pages/{page_id}",
                headers={**_headers(), "Content-Type": "application/json"},
                json={"properties": {
                    "Statut": {"select": {"name": new_status}},
                    "Date": {"date": {"start": today}},
                }},
                timeout=30,
            ).raise_for_status()
            log.info(f"Notion move: déjà dans archive, statut → {new_status}, Date → {today}")
            return page_id
        except requests.RequestException as e:
            log.error(f"Notion move: update status failed: {e}")
            return None

    # Build clone properties
    cloned_props = _clone_properties_for_create(page.get("properties", {}), new_status=new_status)

    # Read original description body
    description = _read_page_description(page_id)
    children = _description_to_blocks(description) if description else None

    create_body = {
        "parent": {"database_id": target},
        "properties": cloned_props,
    }
    if children:
        create_body["children"] = children

    try:
        r = requests.post(
            f"{NOTION_API_BASE}/pages",
            headers={**_headers(), "Content-Type": "application/json"},
            json=create_body,
            timeout=30,
        )
        r.raise_for_status()
        new_page_id = r.json()["id"]
    except requests.RequestException as e:
        log.error(f"Notion move: création dans archive failed: {e}")
        return None

    # Archive source
    try:
        requests.patch(
            f"{NOTION_API_BASE}/pages/{page_id}",
            headers={**_headers(), "Content-Type": "application/json"},
            json={"archived": True},
            timeout=30,
        ).raise_for_status()
    except requests.RequestException as e:
        log.warning(f"Notion move: archive source {page_id} failed: {e}")
        # Not fatal — new page exists

    log.info(f"Notion move: page {page_id} → archive DB (new id {new_page_id}, statut {new_status})")
    return new_page_id
