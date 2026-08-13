"""Seed loader — peuple `companies` à partir de différentes sources.

Sources supportées (sélectionnables par CLI) :
    --source sirene     : INSEE Sirene V3 API (clé requise dans INSEE_API_KEY)
    --source curated    : data/direct_companies_curated.csv (committé, edit libre)
    --source csv FILE   : CSV externe arbitraire (colonnes: siren?,nom,naf?,ville?,effectif?,domain?)

Filtres NAF par défaut (IA / Data / Logiciel) :
    62.01Z  Programmation informatique
    62.02A  Conseil en systèmes et logiciels informatiques
    62.02B  Tierce maintenance
    63.11Z  Traitement de données, hébergement
    72.19Z  R&D autres sciences physiques et naturelles
    70.22Z  Conseil pour les affaires (consulting tech inclus)

Filtres taille effectif INSEE :
    "00" 0 salarié, "01" 1-2, "02" 3-5, "03" 6-9, "11" 10-19, "12" 20-49
    On garde 01–12 par défaut (1-49 salariés).
"""
from __future__ import annotations
import argparse
import csv
import os
import re
import unicodedata
from pathlib import Path
from typing import Iterable

import requests

from utils.logger import get_logger
from .state import Company, upsert_company, init_db, counts_by_phase

log = get_logger(__name__)

INSEE_API = "https://api.insee.fr/api-sirene/3.11/siret"
INSEE_KEY_HEADER = "X-INSEE-Api-Key-Integration"
DEFAULT_NAF = ["62.01Z", "62.02A", "62.02B", "63.11Z", "72.19Z", "70.22Z"]
DEFAULT_EFFECTIFS = ["01", "02", "03", "11", "12"]

CURATED_CSV = Path(__file__).resolve().parent / "data" / "direct_companies_curated.csv"


def _slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:60]


def _key(siren: str | None, name: str, ville: str | None) -> str:
    if siren and siren.strip(): return f"sir:{siren.strip()}"
    return f"name:{_slug(name)}:{_slug(ville or '')}"


# ─── Sirene INSEE ─────────────────────────────────────────────────────────────

def seed_from_sirene(naf_codes: list[str], effectifs: list[str], max_n: int) -> int:
    """Fetch SIRET via Sirene API et upsert dans la DB.

    Requires INSEE_API_KEY env var. Si absent → fail clair, propose curated.
    """
    api_key = os.environ.get("INSEE_API_KEY", "").strip()
    if not api_key:
        log.error("INSEE_API_KEY absent. Inscris-toi sur api.insee.fr (gratuit) ou utilise --source curated.")
        return 0

    # Sirene utilise une syntaxe q= type Lucene. On combine NAF (activitePrincipaleEtablissement)
    # + tranche effectif (trancheEffectifsEtablissement) + état actif.
    naf_q = " OR ".join(f'activitePrincipaleEtablissement:"{c}"' for c in naf_codes)
    eff_q = " OR ".join(f'trancheEffectifsEtablissement:"{c}"' for c in effectifs)
    q = f"({naf_q}) AND ({eff_q}) AND etatAdministratifEtablissement:A"

    headers = {INSEE_KEY_HEADER: api_key, "Accept": "application/json"}
    n_inserted = 0
    cursor = "*"
    page_size = 1000

    while n_inserted < max_n:
        params = {"q": q, "nombre": min(page_size, max_n - n_inserted), "curseur": cursor}
        try:
            r = requests.get(INSEE_API, headers=headers, params=params, timeout=30)
            r.raise_for_status()
            payload = r.json()
        except Exception as e:
            log.error(f"Sirene API err: {e}")
            break

        etabs = payload.get("etablissements", [])
        if not etabs:
            break

        for e in etabs:
            siren = e.get("siren")
            unite = e.get("uniteLegale", {})
            adr = e.get("adresseEtablissement", {})
            name = (unite.get("denominationUniteLegale")
                    or f"{unite.get('prenomUsuelUniteLegale','')} {unite.get('nomUniteLegale','')}".strip())
            ville = adr.get("libelleCommuneEtablissement")
            naf = e.get("uniteLegale", {}).get("activitePrincipaleUniteLegale")
            eff = unite.get("trancheEffectifsUniteLegale")
            if not name: continue
            co = Company(
                key=_key(siren, name, ville), name=name, siren=siren, naf=naf,
                ville=ville, effectif=eff, phase="seeded",
            )
            upsert_company(co)
            n_inserted += 1

        cursor_next = payload.get("header", {}).get("curseurSuivant")
        if not cursor_next or cursor_next == cursor:
            break
        cursor = cursor_next
        log.info(f"Sirene fetched {n_inserted} so far…")

    log.info(f"Sirene: {n_inserted} entreprises seedées")
    return n_inserted


# ─── Curated CSV (committé) ───────────────────────────────────────────────────

def seed_from_csv(path: Path) -> int:
    if not path.exists():
        log.error(f"CSV introuvable: {path}")
        return 0

    n = 0
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = (row.get("nom") or row.get("name") or "").strip()
            if not name: continue
            co = Company(
                key=_key(row.get("siren"), name, row.get("ville")),
                name=name,
                siren=(row.get("siren") or "").strip() or None,
                naf=(row.get("naf") or "").strip() or None,
                ville=(row.get("ville") or "").strip() or None,
                effectif=(row.get("effectif") or "").strip() or None,
                domain=(row.get("domain") or row.get("site") or "").strip() or None,
            )
            upsert_company(co)
            n += 1
    log.info(f"CSV {path.name}: {n} entreprises seedées")
    return n


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main(argv: Iterable[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="seed")
    p.add_argument("--source", choices=("sirene", "curated", "csv"), default="curated")
    p.add_argument("--csv-path", type=Path, help="Pour --source csv")
    p.add_argument("--naf", nargs="*", default=DEFAULT_NAF, help="Codes NAF (Sirene)")
    p.add_argument("--effectifs", nargs="*", default=DEFAULT_EFFECTIFS, help="Tranches effectif (Sirene)")
    p.add_argument("--max", type=int, default=5000, help="Plafond Sirene")
    args = p.parse_args(argv)

    init_db()
    before = sum(counts_by_phase().values())

    if args.source == "sirene":
        seed_from_sirene(args.naf, args.effectifs, args.max)
    elif args.source == "curated":
        seed_from_csv(CURATED_CSV)
    elif args.source == "csv":
        if not args.csv_path:
            log.error("--csv-path requis pour --source csv"); return 1
        seed_from_csv(args.csv_path)

    after = sum(counts_by_phase().values())
    log.info(f"Total companies dans state: {after} (+{after-before})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
