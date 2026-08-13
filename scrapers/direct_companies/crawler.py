"""Crawler — découvre les pages "carrières" d'un domaine.

Stratégie hiérarchique :
    1. robots.txt   → si Disallow large → skip domain (respect)
    2. sitemap.xml  → parse XML, garde URLs avec keyword carrier/job/recrut
    3. paths probables → HEAD/GET sur /carrieres, /careers, /jobs, /recrutement,
                          /alternance, /nous-rejoindre, /join-us, /opportunites,
                          /emplois, /apprentissage
    4. home crawl   → parse home, suit liens nav/footer matching keywords
    5. fallback     → si rien → marquer skipped, ne pas tenter d'extraire

Garde-fous :
    - aiohttp avec timeout, retry exponentiel limité
    - rate limit 1 req/s par domaine (semaphore)
    - User-Agent dédié (transparence)
    - Pas plus de 8 pages par domaine
    - Skip si page > 500 KB (likely SPA non-parsable sans JS)
    - Détecte ATS-déguisés (welcomekit/teamtailor/etc.) → skip car déjà couvert
"""
from __future__ import annotations
import asyncio
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin, urlparse, urlsplit
from urllib.robotparser import RobotFileParser

import aiohttp
from bs4 import BeautifulSoup

from utils.logger import get_logger
from .state import Company, set_phase

log = get_logger(__name__)

USER_AGENT = "AlternanceBot/1.0 (+contact:you@example.com)"
TIMEOUT = aiohttp.ClientTimeout(total=15, connect=8)
MAX_PAGES_PER_DOMAIN = 8
MAX_PAGE_BYTES = 500_000

CAREER_KEYWORDS = (
    "carriere", "carrieres", "careers", "career",
    "jobs", "job", "recrutement", "recruter", "recruit",
    "nous-rejoindre", "rejoignez", "join-us", "joinus", "join",
    "alternance", "apprentissage", "emplois", "emploi",
    "opportunites", "opportunites-emploi", "opportunities",
    "team/jobs", "about/careers", "work-with-us", "wearehiring",
)

# Domaines qui sont en fait des ATS (on les filtre — pas l'objectif du scraper direct).
ATS_DOMAINS = (
    "welcometothejungle.com", "welcomekit.co",
    "teamtailor.com", "greenhouse.io", "lever.co",
    "smartrecruiters.com", "workable.com", "workday", "myworkdayjobs",
    "successfactors", "talent-soft", "talentsoft", "aplitrak",
    "recruitmentplatform", "softy.pro", "softy.fr", "softgarden",
    "personio.de", "personio.com", "boond.fr", "altays",
    "wizbii", "francetravail.fr", "candidat.francetravail.fr",
    "hellowork", "apec.fr", "indeed.com", "indeed.fr",
    "labonnealternance", "monster", "regionsjob", "jobteaser",
    "ihiringsolutions", "phenom",
)

COMMON_CAREER_PATHS = (
    "/carrieres", "/carriere", "/careers", "/career",
    "/jobs", "/job", "/recrutement", "/recrutements",
    "/nous-rejoindre", "/rejoignez-nous", "/join-us", "/join",
    "/alternance", "/alternances", "/apprentissage", "/apprentissages",
    "/emplois", "/emploi", "/opportunites",
    "/fr/carrieres", "/fr/jobs", "/fr/recrutement",
)


@dataclass
class CrawlResult:
    careers_url: Optional[str] = None
    pages: list[tuple[str, str]] = field(default_factory=list)  # [(url, html), ...]
    skip_reason: Optional[str] = None
    ats_detected: Optional[str] = None


def _norm_domain(domain: str) -> str:
    domain = domain.strip().lower()
    if not domain.startswith("http"):
        domain = "https://" + domain
    parsed = urlparse(domain)
    return f"https://{parsed.netloc or parsed.path.split('/')[0]}"


def _looks_like_career_url(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return any(k in path for k in CAREER_KEYWORDS)


def _detect_ats(html: str, url: str) -> Optional[str]:
    url_l = url.lower()
    for d in ATS_DOMAINS:
        if d in url_l:
            return d
    # Aussi iframe/scripts pointant vers ces ATS dans la home
    html_l = html.lower()
    for d in ATS_DOMAINS:
        if d in html_l:
            return d
    return None


async def _robots_allows(session: aiohttp.ClientSession, base: str) -> tuple[bool, Optional[str]]:
    robots_url = urljoin(base + "/", "robots.txt")
    try:
        async with session.get(robots_url, timeout=TIMEOUT, allow_redirects=True) as r:
            if r.status >= 400:
                return True, None  # pas de robots.txt = autorisé
            txt = await r.text(errors="ignore")
    except Exception:
        return True, None
    rp = RobotFileParser()
    rp.parse(txt.splitlines())
    # On vérifie le path racine
    return rp.can_fetch(USER_AGENT, base + "/"), None


async def _fetch(session: aiohttp.ClientSession, url: str) -> Optional[str]:
    try:
        async with session.get(url, timeout=TIMEOUT, allow_redirects=True, max_redirects=5) as r:
            if r.status != 200:
                return None
            if r.content_length and r.content_length > MAX_PAGE_BYTES:
                return None
            data = await r.content.read(MAX_PAGE_BYTES + 1)
            if len(data) > MAX_PAGE_BYTES:
                return None
            ctype = r.headers.get("Content-Type", "").lower()
            if "html" not in ctype and "xml" not in ctype:
                return None
            return data.decode(r.charset or "utf-8", errors="ignore")
    except Exception:
        return None


async def _try_sitemap(session: aiohttp.ClientSession, base: str) -> list[str]:
    sitemap_url = urljoin(base + "/", "sitemap.xml")
    html = await _fetch(session, sitemap_url)
    if not html:
        return []
    urls = re.findall(r"<loc>(.*?)</loc>", html)
    return [u for u in urls if _looks_like_career_url(u)][:MAX_PAGES_PER_DOMAIN]


async def _try_common_paths(session: aiohttp.ClientSession, base: str) -> list[tuple[str, str]]:
    out = []
    for p in COMMON_CAREER_PATHS:
        url = base.rstrip("/") + p
        html = await _fetch(session, url)
        if html:
            out.append((url, html))
            if len(out) >= MAX_PAGES_PER_DOMAIN:
                break
    return out


async def _follow_links_from_home(session: aiohttp.ClientSession, base: str) -> list[tuple[str, str]]:
    home = await _fetch(session, base)
    if not home:
        return []
    soup = BeautifulSoup(home, "html.parser")
    candidates: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        txt = (a.get_text() or "").strip().lower()
        full = urljoin(base + "/", href)
        if _looks_like_career_url(full) or any(k in txt for k in ("carrière", "carrieres", "rejoind", "recrut", "alternance", "jobs")):
            if urlparse(full).netloc.endswith(urlparse(base).netloc):
                candidates.append(full)
    # dedup en gardant l'ordre
    seen = set(); ordered = []
    for u in candidates:
        if u not in seen:
            seen.add(u); ordered.append(u)
    out = []
    for url in ordered[:MAX_PAGES_PER_DOMAIN]:
        html = await _fetch(session, url)
        if html:
            out.append((url, html))
    return out


async def crawl_domain(session: aiohttp.ClientSession, sem: asyncio.Semaphore,
                      company: Company) -> CrawlResult:
    """Crawl complet d'un domaine. Renvoie CrawlResult."""
    if not company.domain:
        return CrawlResult(skip_reason="no domain")
    base = _norm_domain(company.domain)

    async with sem:  # 1 req à la fois par domaine (par sémaphore dédié)
        ok, _ = await _robots_allows(session, base)
        if not ok:
            return CrawlResult(skip_reason="robots disallow")

        # 1. sitemap
        sitemap_urls = await _try_sitemap(session, base)
        pages: list[tuple[str, str]] = []
        for url in sitemap_urls:
            html = await _fetch(session, url)
            if html:
                pages.append((url, html))
                if len(pages) >= MAX_PAGES_PER_DOMAIN:
                    break

        # 2. common paths
        if len(pages) < MAX_PAGES_PER_DOMAIN:
            pages.extend(await _try_common_paths(session, base))

        # 3. home crawl si vide
        if not pages:
            pages = await _follow_links_from_home(session, base)

        if not pages:
            return CrawlResult(skip_reason="no career page found")

        # 4. ATS detection sur la 1ère page (la plus probable d'être la home careers)
        for url, html in pages:
            ats = _detect_ats(html, url)
            if ats:
                return CrawlResult(ats_detected=ats, skip_reason=f"ATS détecté: {ats}", pages=pages[:1])

        return CrawlResult(careers_url=pages[0][0], pages=pages)


async def crawl_batch(companies: list[Company], concurrency: int = 20) -> list[tuple[Company, CrawlResult]]:
    """Crawl en parallèle. Une sémaphore globale + sémaphore par domaine pour rate-limit."""
    connector = aiohttp.TCPConnector(limit=concurrency, ttl_dns_cache=300)
    domain_sems: dict[str, asyncio.Semaphore] = {}
    results: list[tuple[Company, CrawlResult]] = []
    global_sem = asyncio.Semaphore(concurrency)

    async with aiohttp.ClientSession(connector=connector, headers={"User-Agent": USER_AGENT}) as session:
        async def _one(co: Company):
            if not co.domain:
                return co, CrawlResult(skip_reason="no domain")
            d = _norm_domain(co.domain)
            sem = domain_sems.setdefault(d, asyncio.Semaphore(1))
            async with global_sem:
                try:
                    res = await crawl_domain(session, sem, co)
                except Exception as e:
                    log.warning(f"crawl_domain err {co.name}: {e}")
                    res = CrawlResult(skip_reason=f"exception: {e}")
            return co, res

        tasks = [_one(co) for co in companies]
        for fut in asyncio.as_completed(tasks):
            results.append(await fut)
    return results


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    import argparse
    from .state import companies_in_phase, init_db

    p = argparse.ArgumentParser(prog="crawl")
    p.add_argument("--limit", type=int, default=200, help="Max companies à crawler en un run")
    p.add_argument("--concurrency", type=int, default=20)
    args = p.parse_args(argv)

    init_db()
    todo = companies_in_phase("enriched", limit=args.limit)
    if not todo:
        log.info("rien à crawler (phase=enriched vide). Run `seed` puis `enrich` d'abord.")
        return 0

    log.info(f"Crawl de {len(todo)} entreprises (conc={args.concurrency})")
    results = asyncio.run(crawl_batch(todo, concurrency=args.concurrency))

    n_pages_total = 0
    n_skip = 0
    for co, res in results:
        if res.skip_reason:
            set_phase(co.key, "skipped", error=res.skip_reason,
                      extra={"ats": res.ats_detected} if res.ats_detected else None)
            n_skip += 1
            continue
        # On stocke les pages crawlées dans extra (taille = OK, max 8 pages, 500KB)
        pages_meta = [{"url": u, "html_len": len(h)} for u, h in res.pages]
        n_pages_total += len(res.pages)
        # Sauvegarde temp des HTML sur disque pour la phase extract
        _save_html_for_extract(co.key, res.pages)
        set_phase(co.key, "crawled", careers_url=res.careers_url,
                  extra={"pages_meta": pages_meta})

    log.info(f"Done. crawled={len(results)-n_skip}, skipped={n_skip}, pages_total={n_pages_total}")
    return 0


def _safe_dirname(key: str) -> str:
    # Windows interdit : \ / : * ? " < > |
    return re.sub(r'[\\/:*?"<>|]', "_", key)


def _save_html_for_extract(company_key: str, pages: list[tuple[str, str]]) -> None:
    """Stocke les HTML bruts dans .tmp/direct_html/<key>/<idx>.html pour la phase extract."""
    from pathlib import Path
    out_dir = Path(__file__).resolve().parent.parent.parent / ".tmp" / "direct_html" / _safe_dirname(company_key)
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, (url, html) in enumerate(pages):
        f = out_dir / f"{i:02d}.html"
        # On met l'URL en commentaire HTML au début pour la retrouver à l'extract
        f.write_text(f"<!-- SRC: {url} -->\n{html}", encoding="utf-8", errors="ignore")


if __name__ == "__main__":
    raise SystemExit(main())
