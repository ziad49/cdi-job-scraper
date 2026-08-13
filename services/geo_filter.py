"""
Filtre géographique STRICT (2026-05-22) : Prénom vise UNIQUEMENT trois zones.

Zones acceptées :
  - 31 : Haute-Garonne (Toulouse, Blagnac, Colomiers, etc.)
  - 66 : Pyrénées-Orientales (VotreVille, Argelès, Céret, etc.)
  - 06 : Alpes-Maritimes / Côte d'Azur (Nice, Cannes, Antibes, Sophia-Antipolis, etc.)

Toute offre hors de ces 3 départements est skip + loggée dans `.apply-state/geo_skipped.csv`.

Sources d'info pour le filtrage :
  1. Code postal extrait du champ `ville` (priorité 1, le plus fiable)
  2. Nom de ville matché contre une liste blanche
  3. Pattern "Ville (NN)" classique
"""

from __future__ import annotations

import csv
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from utils.logger import get_logger

log = get_logger(__name__)

ALLOWED_DEPTS = {"75", "92", "93", "94"}
_SKIP_LOG = Path(os.environ.get("GEO_SKIPPED_LOG", ".apply-state/geo_skipped.csv"))
ENABLE_GEO_FILTER = os.environ.get("GEO_FILTER", "1") not in {"0", "false", "False"}


# Villes blanches par département (liste non exhaustive mais couvre la majorité)
CITIES_BY_DEPT = {
    "75": {
        "paris",
        "paris 1er", "paris 2e", "paris 3e", "paris 4e", "paris 5e",
        "paris 6e", "paris 7e", "paris 8e", "paris 9e", "paris 10e",
        "paris 11e", "paris 12e", "paris 13e", "paris 14e", "paris 15e",
        "paris 16e", "paris 17e", "paris 18e", "paris 19e", "paris 20e",
    },

    "92": {
        "boulogne-billancourt", "boulogne billancourt",
        "issy-les-moulineaux", "issy les moulineaux",
        "levallois-perret", "levallois perret",
        "courbevoie",
        "puteaux",
        "nanterre",
        "la defense", "la défense",
        "neuilly-sur-seine", "neuilly sur seine",
        "suresnes",
        "colombes",
        "asnieres-sur-seine", "asnières-sur-seine", "asnieres sur seine",
        "clichy",
        "malakoff",
        "montrouge",
        "meudon",
        "clamart",
        "hauts-de-seine", "hauts de seine",
    },

    "93": {
        "saint-denis", "saint denis",
        "montreuil",
        "aubervilliers",
        "pantin",
        "saint-ouen", "saint ouen",
        "noisy-le-grand", "noisy le grand",
        "bobigny",
        "bagnolet",
        "le bourget",
        "seine-saint-denis", "seine saint denis",
    },

    "94": {
        "ivry-sur-seine", "ivry sur seine",
        "vitry-sur-seine", "vitry sur seine",
        "charenton-le-pont", "charenton le pont",
        "vincennes",
        "fontenay-sous-bois", "fontenay sous bois",
        "creteil", "créteil",
        "maisons-alfort", "maisons alfort",
        "nogent-sur-marne", "nogent sur marne",
        "val-de-marne", "val de marne",
    },
}

# Map ville (normalisée) → dept code, pour lookup rapide
_CITY_TO_DEPT: dict[str, str] = {}
for dept, cities in CITIES_BY_DEPT.items():
    for city in cities:
        _CITY_TO_DEPT[city] = dept


def _normalize(text: str) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")  # strip accents
    return text.lower().strip()


def detect_department(ville: str, description: str = "") -> str | None:
    """Try to identify the department of a job offer. Returns dept code or None."""
    if not ville:
        ville = ""

    # 1. Code postal explicite "Toulouse - 31" ou "31000" ou "(06)"
    m = re.search(r"\b(\d{2})(\d{3})\b", ville + " " + description[:500])
    if m:
        dept = m.group(1)
        if dept in ALLOWED_DEPTS:
            return dept
    m = re.search(r"[\s\-\(](\d{2})[\s\)]", ville + " " + description[:300])
    if m:
        dept = m.group(1)
        if dept in ALLOWED_DEPTS:
            return dept

    # 2. Nom de ville matché
    ville_norm = _normalize(ville)
    desc_norm = _normalize(description[:500])
    haystack = ville_norm + " " + desc_norm
    for city, dept in _CITY_TO_DEPT.items():
        # Word-boundary lookup to avoid false positives
        if re.search(rf"\b{re.escape(city)}\b", haystack):
            return dept

    return None


def is_in_zone(ville: str, description: str = "") -> bool:
    """True si l'offre est dans une zone autorisée."""
    return detect_department(ville, description) in ALLOWED_DEPTS


def _log_skip(entreprise: str, poste: str, ville: str, url: str) -> None:
    _SKIP_LOG.parent.mkdir(parents=True, exist_ok=True)
    new_file = not _SKIP_LOG.exists()
    with _SKIP_LOG.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["timestamp", "entreprise", "poste", "ville", "url"])
        w.writerow([
            datetime.now().isoformat(timespec="seconds"),
            entreprise, poste, ville, url,
        ])


def filter_offers_by_geo(offers: list) -> list:
    """Garde uniquement les offres à Paris et en proche couronne."""
    if not ENABLE_GEO_FILTER:
        log.info("[GEO] Filter disabled (GEO_FILTER=0)")
        return offers

    kept = []
    skipped = 0
    by_dept = {"75": 0, "92": 0, "93": 0, "94": 0}
    for o in offers:
        ville = getattr(o, "ville", "") or ""
        desc = getattr(o, "description", "") or ""
        dept = detect_department(ville, desc)
        if dept in ALLOWED_DEPTS:
            kept.append(o)
            by_dept[dept] += 1
        else:
            skipped += 1
            _log_skip(
                getattr(o, "entreprise", ""),
                getattr(o, "titre", ""),
                ville,
                getattr(o, "url", ""),
            )

    log.info(
        f"[GEO] {len(kept)} offres dans la cible "
        f"(75:{by_dept['75']} 92:{by_dept['92']} "
        f"93:{by_dept['93']} 94:{by_dept['94']}), "
        f"{skipped} skip"
    )
    return kept
