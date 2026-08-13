"""State persistant pour le sync Gmail → Notion Refusés.

Stocke :
  - last_synced_at : ISO date du dernier sync réussi (init = 2026-05-13)
  - last_refus_signatures : signatures des 2 derniers refus ajoutés (overlap idempotence)

Le sync lit Gmail à partir de (last_synced_at - SAFETY_OVERLAP_DAYS) pour rattraper
les mails retardés, et déduplique via les signatures + une lecture du Refusés DB.
"""
from __future__ import annotations
import json, os, re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / ".tmp" / "refus_last_sync.json"
DEFAULT_START_DATE = "2026-05-13"
SAFETY_OVERLAP_DAYS = 2
SIGNATURE_OVERLAP_COUNT = 2


def make_signature(entreprise: str, poste: str = "") -> str:
    """Signature stable d'un refus : entreprise::poste-slug, sans accents/ponctuation."""
    def slug(s: str) -> str:
        s = (s or "").lower().strip()
        s = re.sub(r"[àáâä]", "a", s)
        s = re.sub(r"[éèêë]", "e", s)
        s = re.sub(r"[îï]", "i", s)
        s = re.sub(r"[ôö]", "o", s)
        s = re.sub(r"[ûüù]", "u", s)
        s = re.sub(r"[ç]", "c", s)
        s = re.sub(r"[^a-z0-9]+", "-", s)
        return s.strip("-")
    return f"{slug(entreprise)}::{slug(poste)[:40]}"


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {"last_synced_at": DEFAULT_START_DATE, "last_refus_signatures": []}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"last_synced_at": DEFAULT_START_DATE, "last_refus_signatures": []}


def save_state(*, last_synced_at: str, last_refus_signatures: list[str]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps({
            "last_synced_at": last_synced_at,
            "last_refus_signatures": last_refus_signatures[-SIGNATURE_OVERLAP_COUNT:],
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def gmail_after_date(state: dict) -> str:
    """Date pour la query Gmail `after:YYYY/MM/DD` = last_synced - SAFETY_OVERLAP_DAYS."""
    import datetime as _dt
    try:
        d = _dt.date.fromisoformat(state["last_synced_at"][:10])
    except Exception:
        d = _dt.date.fromisoformat(DEFAULT_START_DATE)
    return (d - _dt.timedelta(days=SAFETY_OVERLAP_DAYS)).strftime("%Y/%m/%d")


def today_iso() -> str:
    return date.today().isoformat()
