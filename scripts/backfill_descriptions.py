"""
scripts/backfill_descriptions.py — Backfill offer descriptions into Notion page bodies.

For existing offers that only have Notes or no body description,
this script re-scrapes the offer URL to get the full description
and writes it into the Notion page body.

Usage:
    python scripts/backfill_descriptions.py                # all "À postuler"
    python scripts/backfill_descriptions.py --status "En attente"
    python scripts/backfill_descriptions.py --limit 5      # test with 5 first
    python scripts/backfill_descriptions.py --dry-run      # preview only
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

# Ensure project root is in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

load_dotenv()

import config
import importlib

importlib.reload(config)

from services.notion_client import (
    append_description_to_page,
    _read_page_description,
    query_all_offers,
    query_offers_by_status,
    update_offer_status,
)
from services.apply_locks import is_offer_locked
from services.offer_description import fetch_offer_description_result

log = logging.getLogger("backfill")

def filter_offers(
    offers: list[dict],
    *,
    domain_filters: list[str] | None = None,
) -> list[dict]:
    """Optionally narrow offers to a subset of URL domain substrings."""
    if domain_filters:
        normalized_filters = [d.lower() for d in domain_filters]
        return [
            o for o in offers
            if any(domain in o["url"].lower() for domain in normalized_filters)
        ]
    return list(offers)


def backfill_offers(
    offers: list[dict],
    *,
    dry_run: bool = False,
    mark_unavailable: bool = False,
    rate_limit_seconds: float = 1.0,
) -> tuple[int, int, int, int]:
    """Backfill descriptions for a pre-filtered list of offers."""
    backfilled = 0
    skipped = 0
    failed = 0
    blocked = 0

    for i, offer in enumerate(offers, 1):
        company = offer["entreprise"]
        title = offer.get("poste", "")
        url = offer["url"]
        page_id = offer["page_id"]

        if is_offer_locked(page_id):
            log.info(f"[{i}/{len(offers)}] {company}: locked by an active agent, skipping")
            skipped += 1
            continue

        existing = _read_page_description(page_id)
        if existing:
            log.info(f"[{i}/{len(offers)}] {company}: already has description, skipping")
            skipped += 1
            continue

        log.info(f"[{i}/{len(offers)}] {company}: scraping description from {url[:60]}...")
        result = fetch_offer_description_result(url, title=title, company=company)

        if result.unavailable:
            log.warning(f"  -> Offer unavailable ({result.reason})")
            if mark_unavailable:
                if dry_run:
                    log.info(f"  -> DRY RUN: would mark Plus dispo for {page_id[:8]}...")
                elif update_offer_status(page_id, "Plus dispo"):
                    log.info("  -> Marked Plus dispo")
                else:
                    log.warning("  -> Failed to mark Plus dispo")
            failed += 1
            continue

        if result.blocked:
            log.warning(f"  -> Offer blocked by site security ({result.reason})")
            blocked += 1
            continue

        description = result.description

        if not description:
            log.warning(f"  → Could not scrape description for {company}")
            failed += 1
            continue

        log.info(f"  → Got {len(description)} chars")

        if dry_run:
            log.info(f"  → DRY RUN: would write to Notion page {page_id[:8]}...")
            log.info(f"  → Preview: {description[:150]}...")
            backfilled += 1
        else:
            if append_description_to_page(page_id, description):
                backfilled += 1
                log.info("  → Written to Notion")
            else:
                failed += 1

        if rate_limit_seconds:
            time.sleep(rate_limit_seconds)

    return backfilled, skipped, failed, blocked


def main():
    parser = argparse.ArgumentParser(description="Backfill offer descriptions into Notion")
    parser.add_argument("--status", default="À postuler", help="Notion status to filter")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all offers in the database, regardless of status",
    )
    parser.add_argument("--limit", type=int, default=0, help="Max offers to process")
    parser.add_argument("--dry-run", action="store_true", help="Preview only, no writes")
    parser.add_argument(
        "--domain",
        action="append",
        default=[],
        help="Only process offers whose URL contains this domain substring. Can be repeated.",
    )
    parser.add_argument(
        "--mark-unavailable",
        action="store_true",
        help="Mark confidently expired offers as Plus dispo",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    if args.all:
        offers = query_all_offers()
        log.info(f"Found {len(offers)} offers across the whole database")
    else:
        offers = query_offers_by_status(args.status)
        log.info(f"Found {len(offers)} offers with status '{args.status}'")

    original_count = len(offers)
    offers = filter_offers(offers)
    if len(offers) < original_count:
        log.info(f"Filtered out {original_count - len(offers)} aggregator URLs")

    if args.domain:
        original_count = len(offers)
        offers = filter_offers(offers, domain_filters=args.domain)
        log.info(f"Domain filter kept {len(offers)}/{original_count} offers")

    if args.limit > 0:
        offers = offers[:args.limit]

    backfilled, skipped, failed, blocked = backfill_offers(
        offers,
        dry_run=args.dry_run,
        mark_unavailable=args.mark_unavailable,
    )

    print(f"\n{'='*50}")
    print(
        f"Backfill complete: {backfilled} written, {skipped} skipped, "
        f"{failed} failed, {blocked} blocked"
    )
    print(f"{'='*50}")


if __name__ == "__main__":
    main()
