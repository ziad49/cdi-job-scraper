#!/usr/bin/env python
"""
migrate_auth_bundle.py — Splitte les sources legacy en fichiers canoniques.

Sources lues (jamais modifiées) :
  - Le bundle de travail le plus récent : `spotter/auth/claude-master-v*.json`
    (sélectionné par mtime).
  - Les fichiers per-agent : `<site>-claude*.json` pour chaque site connu.

Pour chaque site de `services.auth_store.KNOWN_SITES`, on extrait :
  - Les cookies dont `domain` matche le `domain` du site (suffix match après
    strip du `.` initial).
  - Les origins dont l'URL contient le `domain` du site.

On écrit le résultat dans `spotter/auth/<site>.json` (canonique). Pour
résoudre les conflits (même (name, domain, path) trouvé dans plusieurs
sources), la source la plus RÉCENTE gagne.

Aucune source n'est modifiée ni supprimée. Aucun login.

Usage :
  py scripts/migrate_auth_bundle.py                # migre tout
  py scripts/migrate_auth_bundle.py --dry-run      # juste rapporte
  py scripts/migrate_auth_bundle.py --site wttj    # un seul
  py scripts/migrate_auth_bundle.py --force        # écrase les canoniques existants
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Iterable

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.auth_store import KNOWN_SITES, auth_dir, auth_path, list_known_sites


# ─── Source discovery ───────────────────────────────────────────────────────

def find_sources(d: Path) -> list[Path]:
    """Returns sources ordered by mtime ASCENDING (oldest first). When merged
    in this order, the most recent source overwrites older ones."""
    bundles = sorted(
        d.glob("claude-master-v*.json"),
        key=lambda p: p.stat().st_mtime,
    )
    most_recent_bundle = bundles[-1:] if bundles else []

    per_agent: list[Path] = []
    for site in list_known_sites():
        per_agent.extend(d.glob(f"{site}-claude*.json"))
    per_agent.sort(key=lambda p: p.stat().st_mtime)

    # Combine and uniq (most_recent_bundle is one file; per_agent has many).
    # Order: per-agent (oldest → newest), then bundle (which is the most
    # authoritative single source so we put it last to win on conflicts).
    seen: set[Path] = set()
    out: list[Path] = []
    for p in per_agent + most_recent_bundle:
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


# ─── Domain match ───────────────────────────────────────────────────────────

def _normalize_cookie_domain(domain: str) -> str:
    return (domain or "").lstrip(".").lower()


def cookie_matches_site(cookie: dict, site_domain: str) -> bool:
    """A cookie matches the site if its (normalized) domain == site_domain
    OR ends with `.site_domain`. Catches `.welcometothejungle.com`,
    `www.welcometothejungle.com`, `secure.indeed.com`, etc."""
    cd = _normalize_cookie_domain(cookie.get("domain", ""))
    sd = (site_domain or "").lstrip(".").lower()
    if not cd or not sd:
        return False
    return cd == sd or cd.endswith("." + sd)


def origin_matches_site(origin_url: str, site_domain: str) -> bool:
    """An origin matches if site_domain is the host suffix of the origin URL."""
    if not origin_url or not site_domain:
        return False
    o = origin_url.lower()
    sd = site_domain.lstrip(".").lower()
    # crude but sufficient: site_domain appears as a host component
    return f"//{sd}" in o or f".{sd}" in o or f"/{sd}/" in o or f"/{sd}" in o


# ─── Split logic ────────────────────────────────────────────────────────────

def merge_sources(sources: list[Path]) -> tuple[dict, dict]:
    """Walk `sources` in order; later sources overwrite earlier on key match.

    Returns (cookies_by_key, origins_by_url):
      cookies_by_key : {(name, domain, path): cookie_dict}
      origins_by_url : {origin_url: origin_dict}
    """
    cookies_by_key: dict[tuple, dict] = {}
    origins_by_url: dict[str, dict] = {}
    for src in sources:
        try:
            data = json.loads(src.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"  [skip] {src.name}: {e}", file=sys.stderr)
            continue
        for c in data.get("cookies", []) or []:
            key = (c.get("name", ""),
                   _normalize_cookie_domain(c.get("domain", "")),
                   c.get("path", ""))
            cookies_by_key[key] = c
        for o in data.get("origins", []) or []:
            origin = (o.get("origin") or "").lower()
            if not origin:
                continue
            origins_by_url[origin] = o
    return cookies_by_key, origins_by_url


def split_for_site(
    cookies_by_key: dict[tuple, dict],
    origins_by_url: dict[str, dict],
    site_domain: str,
) -> dict:
    """Build a Playwright storage_state for the given site."""
    cookies = [c for c in cookies_by_key.values()
               if cookie_matches_site(c, site_domain)]
    origins = [o for url, o in origins_by_url.items()
               if origin_matches_site(url, site_domain)]
    return {"cookies": cookies, "origins": origins}


def has_meaningful_content(state: dict) -> bool:
    """Skip writing a canonical if we couldn't find anything."""
    return bool(state.get("cookies") or state.get("origins"))


# ─── Migration runner ───────────────────────────────────────────────────────

def migrate(
    sites: Iterable[str] | None = None,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> list[dict]:
    """Returns a report list: [{site, source_count, cookies, origins, output, action}]."""
    d = auth_dir()
    sources = find_sources(d)
    print(f"[migrate] auth_dir = {d}")
    print(f"[migrate] {len(sources)} source(s) ordered oldest→newest:")
    for s in sources:
        from datetime import datetime
        mtime = datetime.fromtimestamp(s.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        print(f"          - {s.name}  ({mtime}, {s.stat().st_size // 1024} KB)")

    if not sources:
        print("[migrate] No sources found. Nothing to do.")
        return []

    cookies_by_key, origins_by_url = merge_sources(sources)
    print(f"[migrate] merged: {len(cookies_by_key)} unique cookies, "
          f"{len(origins_by_url)} origins")

    target_sites = list(sites) if sites else list_known_sites()
    report: list[dict] = []
    for site in target_sites:
        meta = KNOWN_SITES.get(site)
        if not meta:
            print(f"  ✗ {site}: unknown in KNOWN_SITES — skip")
            continue
        site_domain = meta["domain"]
        state = split_for_site(cookies_by_key, origins_by_url, site_domain)
        out = auth_path(site)
        n_cookies = len(state["cookies"])
        n_origins = len(state["origins"])

        # Decide which sources contributed (informational).
        contributing = sorted({
            src.name for src in sources
            for c in (json.loads(src.read_text(encoding="utf-8")).get("cookies", []))
            if cookie_matches_site(c, site_domain)
        })

        action = ""
        if not has_meaningful_content(state):
            action = "no_match"
        elif out.exists() and not force:
            action = "skip_exists"
        elif dry_run:
            action = "would_write"
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            action = "written"

        report.append({
            "site": site, "domain": site_domain,
            "cookies": n_cookies, "origins": n_origins,
            "output": str(out), "action": action,
            "sources": contributing,
        })

        if action == "no_match":
            print(f"  · {site:18s} (no cookies for {site_domain})")
        elif action == "skip_exists":
            print(f"  · {site:18s} skip (exists, use --force to overwrite)")
        else:
            tag = "DRY-RUN" if action == "would_write" else "WRITE"
            print(f"  ✓ {site:18s} [{tag}] {n_cookies} cookies, "
                  f"{n_origins} origins  ← {', '.join(contributing[:3]) or '(none)'}"
                  + (f", +{len(contributing) - 3}" if len(contributing) > 3 else ""))

    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", help="Migrate only this site")
    parser.add_argument("--dry-run", action="store_true",
                        help="Don't write anything, just report")
    parser.add_argument("--force", action="store_true",
                        help="Overwrite existing canonical files")
    parser.add_argument("--json", action="store_true",
                        help="Machine-readable output")
    args = parser.parse_args()

    sites = [args.site] if args.site else None
    report = migrate(sites=sites, dry_run=args.dry_run, force=args.force)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        n_written = sum(1 for r in report if r["action"] == "written")
        n_would = sum(1 for r in report if r["action"] == "would_write")
        n_skip = sum(1 for r in report if r["action"] == "skip_exists")
        n_none = sum(1 for r in report if r["action"] == "no_match")
        print(f"\n[migrate] {n_written} written, {n_would} would-write "
              f"(dry-run), {n_skip} skipped (exists), {n_none} no-match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
