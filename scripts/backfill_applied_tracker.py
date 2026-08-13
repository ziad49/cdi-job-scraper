"""
Backfill du tracker SQLite à partir de l'historique Notion.

Importe toutes les offres avec statut Postulée / En attente / Postulee
depuis Notion dans la table applications du tracker, pour qu'elles ne
soient pas re-postulées par le pipeline.

Usage :
    python scripts/backfill_applied_tracker.py
    python scripts/backfill_applied_tracker.py --dry-run
"""

from __future__ import annotations

import argparse
import sys

sys.path.insert(0, ".")

from dotenv import load_dotenv
load_dotenv()

from services.notion_client import query_offers
from services.applied_tracker import mark_applied, is_applied


APPLIED_STATUSES = ["Postulée", "Postulee", "En attente", "En entretien"]


def main():
    parser = argparse.ArgumentParser(description="Backfill applied_tracker from Notion")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be imported")
    args = parser.parse_args()

    total = 0
    new = 0
    skipped = 0
    for status in APPLIED_STATUSES:
        try:
            offers = query_offers(status=status)
        except Exception as e:
            print(f"[NOTION] {status}: skip ({e.__class__.__name__})")
            continue
        print(f"[NOTION] {status}: {len(offers)} offres")
        for o in offers:
            total += 1
            url = o.get("url", "")
            entreprise = o.get("entreprise", "")
            if not url and not entreprise:
                continue
            if is_applied(url, entreprise):
                skipped += 1
                continue
            if args.dry_run:
                print(f"  WOULD MARK: {entreprise} | {o.get('poste','')} | {url}")
                new += 1
                continue
            mark_applied(
                url=url,
                entreprise=entreprise,
                poste=o.get("poste", ""),
                ville=o.get("ville", ""),
                source=o.get("source", ""),
                page_id=o.get("page_id", ""),
                archive_path="",  # no archive for historical entries
            )
            new += 1

    print(f"\nTotal scanné: {total}")
    print(f"Déjà dans tracker: {skipped}")
    if args.dry_run:
        print(f"À importer: {new}")
    else:
        print(f"Importés: {new}")


if __name__ == "__main__":
    main()
