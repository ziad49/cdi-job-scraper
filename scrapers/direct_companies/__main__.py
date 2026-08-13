"""Entry point unifié : `py -m scrapers.direct_companies <phase> [args]`

Phases (chacune idempotente, reprenable, sauvée dans SQLite) :
    seed     → peuple companies depuis curated CSV ou Sirene API
    enrich   → résout domaine web manquant via DuckDuckGo
    crawl    → robots + sitemap + paths + home → HTML pages stockés
    extract  → Gemini Flash → table offers
    push     → Notion Pipeline (avec dedup cross-source)
    all      → tout enchaîné (en mode "boost" par batch)
    status   → résumé des phases en cours
    reset    → drop la DB (debug)
"""
from __future__ import annotations
import argparse
import sys
from typing import Optional

from utils.logger import get_logger
from .state import init_db, counts_by_phase, DB_PATH

log = get_logger(__name__)


def cmd_status(_: argparse.Namespace) -> int:
    init_db()
    counts = counts_by_phase()
    if not counts:
        print("DB vide. Lance `seed` d'abord.")
        return 0
    print(f"State DB: {DB_PATH}")
    print("Phase counts:")
    for ph in ("seeded", "enriched", "crawled", "extracted", "pushed", "skipped", "errored"):
        n = counts.get(ph, 0)
        print(f"  {ph:10s} : {n}")
    return 0


def cmd_reset(_: argparse.Namespace) -> int:
    if DB_PATH.exists():
        DB_PATH.unlink()
        print(f"Supprimé: {DB_PATH}")
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    """Pipeline complet : seed → enrich → crawl → extract → push.
    Chaque phase est bornée par args.batch.
    """
    from . import seed, enrich, crawler, extractor, push
    log.info(f"=== ALL pipeline (batch={args.batch}) ===")
    seed.main(["--source", args.source])
    enrich.main(["--limit", str(args.batch)])
    crawler.main(["--limit", str(args.batch), "--concurrency", str(args.concurrency)])
    extractor.main(["--limit", str(args.batch)])
    push.main([] if not args.dry_run else ["--dry-run"])
    return cmd_status(args)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="direct_companies")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # phases individuelles : on délègue à leur module via leur main()
    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("reset").set_defaults(func=cmd_reset)

    p_all = sub.add_parser("all", help="seed→enrich→crawl→extract→push")
    p_all.add_argument("--source", default="curated", choices=("curated", "sirene"))
    p_all.add_argument("--batch", type=int, default=100)
    p_all.add_argument("--concurrency", type=int, default=20)
    p_all.add_argument("--dry-run", action="store_true")
    p_all.set_defaults(func=cmd_all)

    # phases brutes (passthrough vers leur own main)
    for name, modname in (
        ("seed", "scrapers.direct_companies.seed"),
        ("enrich", "scrapers.direct_companies.enrich"),
        ("crawl", "scrapers.direct_companies.crawler"),
        ("extract", "scrapers.direct_companies.extractor"),
        ("push", "scrapers.direct_companies.push"),
    ):
        sp = sub.add_parser(name, add_help=False, help=f"Phase {name} (voir --help du module)")
        sp.set_defaults(passthrough=modname)

    # On parse seulement le 1er token pour décider du dispatch
    args, rest = parser.parse_known_args(argv)
    if hasattr(args, "passthrough"):
        import importlib
        mod = importlib.import_module(args.passthrough)
        return mod.main(rest)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
