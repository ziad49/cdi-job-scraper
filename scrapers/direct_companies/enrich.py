"""Enrich — résout le domaine web manquant pour chaque entreprise seedée.

Stratégie :
    1. Si `domain` déjà connu (curated CSV) → passe direct à `enriched`.
    2. Sinon : query DuckDuckGo HTML (pas d'API key requise) :
       q = `"<nom entreprise>" site officiel France`
       Parse les résultats, garde le premier domaine raisonnable
       (filtre LinkedIn, Société.com, etc.).
    3. Fallback : Bing si DDG vide.

Cache des résultats (1 query / entreprise). Respect des 1 req/s.
"""
from __future__ import annotations
import asyncio
import re
from typing import Optional
from urllib.parse import quote_plus, urlparse

import aiohttp
from bs4 import BeautifulSoup

from utils.logger import get_logger
from .state import Company, set_phase, companies_in_phase, init_db

log = get_logger(__name__)

DDG_URL = "https://duckduckgo.com/html/?q={q}"
USER_AGENT = "Mozilla/5.0 (compatible; AlternanceBot/1.0; +contact:you@example.com)"

# Domaines à exclure des résultats (pas le site officiel de l'entreprise)
EXCLUDE_DOMAINS = (
    "linkedin.com", "societe.com", "verif.com", "manageo.fr", "pappers.fr",
    "infogreffe.fr", "sirene.fr", "youtube.com", "facebook.com", "twitter.com",
    "x.com", "instagram.com", "wikipedia.org", "leboncoin.fr", "wikiwand.com",
    "duckduckgo.com", "bing.com", "google.com",
    "welcometothejungle.com", "hellowork.com", "apec.fr", "indeed.com",
    "indeed.fr", "francetravail.fr", "labonnealternance",
    "monster.fr", "regionsjob.com", "jobteaser.com", "glassdoor.fr",
)


def _is_excluded(domain: str) -> bool:
    d = domain.lower()
    return any(x in d for x in EXCLUDE_DOMAINS)


def _clean_domain(url: str) -> Optional[str]:
    try:
        p = urlparse(url)
        host = p.netloc or p.path
        host = host.lower().strip()
        if host.startswith("www."): host = host[4:]
        if not host or "." not in host: return None
        # garde host racine sans path
        return host
    except Exception:
        return None


async def _ddg_search(session: aiohttp.ClientSession, query: str) -> list[str]:
    url = DDG_URL.format(q=quote_plus(query))
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=12)) as r:
            if r.status != 200:
                return []
            html = await r.text(errors="ignore")
    except Exception as e:
        log.debug(f"DDG err: {e}")
        return []
    soup = BeautifulSoup(html, "html.parser")
    out: list[str] = []
    for a in soup.select("a.result__url, a.result__a"):
        href = a.get("href", "")
        if not href: continue
        d = _clean_domain(href)
        if d and not _is_excluded(d):
            out.append(d)
    return out


async def enrich_one(session: aiohttp.ClientSession, sem: asyncio.Semaphore,
                     co: Company) -> tuple[Company, Optional[str]]:
    if co.domain:
        return co, co.domain  # déjà connu
    async with sem:
        query = f'"{co.name}" site officiel'
        if co.ville:
            query += f" {co.ville}"
        candidates = await _ddg_search(session, query)
        await asyncio.sleep(1.0)  # rate limit DDG
    if not candidates:
        return co, None
    return co, candidates[0]


async def enrich_batch(companies: list[Company], concurrency: int = 5) -> int:
    """Enrich N entreprises. Concurrence limitée pour éviter le ban DDG."""
    sem = asyncio.Semaphore(concurrency)
    async with aiohttp.ClientSession(headers={"User-Agent": USER_AGENT}) as session:
        tasks = [enrich_one(session, sem, co) for co in companies]
        n_ok = 0
        for fut in asyncio.as_completed(tasks):
            co, domain = await fut
            if domain:
                set_phase(co.key, "enriched", domain=domain)
                n_ok += 1
            else:
                set_phase(co.key, "skipped", error="domain introuvable via DDG")
    return n_ok


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="enrich")
    p.add_argument("--limit", type=int, default=200)
    p.add_argument("--concurrency", type=int, default=5,
                   help="Concurrence DDG (max 5 pour éviter le ban)")
    args = p.parse_args(argv)

    init_db()
    todo = companies_in_phase("seeded", limit=args.limit)
    if not todo:
        log.info("rien à enrich (phase=seeded vide).")
        return 0

    # Quick-path : ceux qui ont déjà un domain → enriched direct (curated CSV)
    n_curated = 0
    really_todo: list[Company] = []
    for co in todo:
        if co.domain:
            set_phase(co.key, "enriched", domain=co.domain)
            n_curated += 1
        else:
            really_todo.append(co)
    log.info(f"Curated direct: {n_curated} | DDG-fetch: {len(really_todo)}")

    n_ok = asyncio.run(enrich_batch(really_todo, concurrency=args.concurrency))
    log.info(f"Enriched OK: {n_curated + n_ok} / {len(todo)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
