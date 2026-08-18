"""
Auth store — source unique de vérité pour les sessions ATS sauvegardées.

Why this exists
---------------
Avant : `spotter/auth/{site}-{agent}.json` divergeait par agent. claude-1 et
claude-2 chargeaient des états différents, le user devait se relogger pour
chaque agent. Et au lancement, seuls wttj + hellowork étaient chargés —
Workday, Apec, Indeed, etc. partaient froids.

Maintenant : un fichier canonique `spotter/auth/{site}.json` par site. Tous
les agents chargent le même. Le user se logge UNE FOIS via
`scripts/refresh_auth.py --site X` (manuel, ouvre Chrome visible, attend
ENTER). Aucun login auto, jamais.

API
---
    KNOWN_SITES                    dict site → metadata (login_url, check_url,
                                   check_marker, domain pour credentials_manager)
    auth_dir()                     répertoire canonique (`spotter/auth/`)
    auth_path(site)                Path `spotter/auth/{site}.json`
    list_known_sites()             noms triés des sites connus
    list_saved_sites()             sites présents sur disque (canonical files)
    is_master_bundle(filename)     True pour les legacy `claude-master-*.json`
    site_for_url(url)              déduit site à partir d'une URL (best-effort)

Le `KNOWN_SITES` enregistre, pour chaque site :
  - login_url      : URL où le user va se logger manuellement
  - check_url      : URL réservée aux connectés (pour le freshness check)
  - check_marker   : sous-chaîne attendue dans le snapshot si auth OK
  - domain         : domaine canonique tel que credentials_manager le stocke

Réutilise volontairement les domaines présents dans credentials_manager
(pas de double source).
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

import config

ROOT = Path(__file__).resolve().parent.parent
AUTH_DIR = ROOT / "spotter" / "auth"
_FULL_NAME_MARKER = config.CANDIDATE_FULL_NAME or "Mon profil"
_FIRST_NAME_MARKER = config.CANDIDATE_FIRST_NAME or _FULL_NAME_MARKER
_EMAIL_MARKER = (config.CANDIDATE_EMAIL or "Mon compte").split("@", 1)[0]


# ─── Catalogue des sites ─────────────────────────────────────────────────────
# Chaque entrée :
#   login_url    : URL à ouvrir pour le login manuel
#   check_url    : URL "reserved-to-logged-in" pour vérifier la fraîcheur
#   check_marker : sous-chaîne attendue dans le HTML/snapshot si auth OK
#                  (généralement le nom du candidat ou l'email)
#   domain       : utilisé par services.credentials_manager
KNOWN_SITES: dict[str, dict] = {
    "wttj": {
        "login_url":    "https://www.welcometothejungle.com/fr/users/login",
        "check_url":    "https://www.welcometothejungle.com/fr/me",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "welcometothejungle.com",
    },
    "hellowork": {
        "login_url":    "https://www.hellowork.com/fr-fr/candidat/connexion.html",
        "check_url":    "https://www.hellowork.com/fr-fr/candidat/mon-compte/",
        "check_marker": _EMAIL_MARKER,
        "domain":       "hellowork.com",
    },
    "apec": {
        "login_url":    "https://www.apec.fr/candidat/recherche-emploi/connexion.html",
        # Where logged-in users land. Confirmed live 2026-05-31 : URL après login.
        "check_url":    "https://www.apec.fr/candidat/mon-espace.html",
        # Apec n'affiche pas l'email sur cette page. Le title "Mon espace | Apec"
        # est exclusivement visible aux utilisateurs connectés.
        "check_marker": "Mon espace",
        "domain":       "apec.fr",
    },
    "indeed": {
        "login_url":    "https://secure.indeed.com/account/login",
        "check_url":    "https://myjobs.indeed.com/",
        "check_marker": _EMAIL_MARKER,
        "domain":       "indeed.com",
    },
    "linkedin": {
        "login_url":    "https://www.linkedin.com/login",
        "check_url":    "https://www.linkedin.com/feed/",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "linkedin.com",
    },
    "smartrecruiters": {
        "login_url":    "https://www.smartrecruiters.com/",
        "check_url":    "https://www.smartrecruiters.com/account",
        "check_marker": _EMAIL_MARKER,
        "domain":       "smartrecruiters.com",
    },
    "workday-thales": {
        "login_url":    "https://thales.wd3.myworkdayjobs.com/Careers",
        "check_url":    "https://thales.wd3.myworkdayjobs.com/en-US/Careers/userHome",
        "check_marker": _FIRST_NAME_MARKER,
        "domain":       "thales.wd3.myworkdayjobs.com",
    },
    "successfactors": {
        "login_url":    "https://career5.successfactors.eu/",
        "check_url":    "https://career5.successfactors.eu/",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "successfactors.eu",
    },
    "softy": {
        "login_url":    "https://app.softy.pro/login",
        "check_url":    "https://app.softy.pro/",
        "check_marker": _EMAIL_MARKER,
        "domain":       "softy.pro",
    },
    "talentsoft": {
        "login_url":    "https://you.talent-soft.com/connect.aspx",
        "check_url":    "https://you.talent-soft.com/",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "talent-soft.com",
    },
    "lever": {
        "login_url":    "https://hire.lever.co/",
        "check_url":    "https://jobs.lever.co/",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "lever.co",
    },
    "lumesse": {
        "login_url":    "https://career.lumesse.com/",
        "check_url":    "https://career.lumesse.com/",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "recruitmentplatform.com",
    },
    "icims": {
        "login_url":    "https://careers-portal.icims.com/sign_in",
        "check_url":    "https://careers-portal.icims.com/",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "icims.com",
    },
    "adequasys": {
        "login_url":    "https://adequasys.com/",
        "check_url":    "https://adequasys.com/",
        "check_marker": _FULL_NAME_MARKER,
        "domain":       "adequasys.com",
    },
}


# Master-bundle legacy filenames to skip when listing saved sites.
_MASTER_BUNDLE_RE = re.compile(
    r"^(claude-master.*|claude-wttj-all|wttj-claude.*|hellowork-claude.*)\.json$",
    re.IGNORECASE,
)


def auth_dir() -> Path:
    """Canonical auth directory. Override via SPOTTER_AUTH_DIR env var (tests)."""
    override = os.environ.get("SPOTTER_AUTH_DIR")
    return Path(override) if override else AUTH_DIR


def auth_path(site: str) -> Path:
    return auth_dir() / f"{site}.json"


def is_master_bundle(filename: str) -> bool:
    return bool(_MASTER_BUNDLE_RE.match(filename))


def list_known_sites() -> list[str]:
    return sorted(KNOWN_SITES.keys())


def list_saved_sites() -> list[str]:
    """Sites with a canonical `<site>.json` present on disk. Master bundles
    and per-agent variants are intentionally skipped."""
    d = auth_dir()
    if not d.is_dir():
        return []
    out: list[str] = []
    for p in sorted(d.glob("*.json")):
        if is_master_bundle(p.name):
            continue
        # Skip per-agent variants like 'wttj-claude-1.json' that are not in
        # KNOWN_SITES — they belong to the legacy per-agent regime.
        stem = p.stem
        if stem in KNOWN_SITES or "-" not in stem:
            out.append(stem)
    return out


def site_for_url(url: str) -> str | None:
    """Best-effort match from URL → site key. Returns None if unmatched."""
    if not url:
        return None
    u = url.lower()
    for site, meta in KNOWN_SITES.items():
        if meta["domain"] in u:
            return site
    return None


# ─── CLI for bash / shell consumers ──────────────────────────────────────────
def _main(argv: list[str]) -> int:
    import json
    import sys

    if not argv:
        print("usage: python -m services.auth_store "
              "{list-known|list-saved|path <site>|catalog}", file=sys.stderr)
        return 2

    cmd = argv[0]
    if cmd == "list-known":
        for s in list_known_sites():
            print(s)
        return 0
    if cmd == "list-saved":
        # Bash consumes this : one site per line. Use this in start_browsers.sh
        # to know what to state-load at startup.
        for s in list_saved_sites():
            print(s)
        return 0
    if cmd == "path":
        if len(argv) < 2:
            print("usage: ... path <site>", file=sys.stderr)
            return 2
        print(auth_path(argv[1]))
        return 0
    if cmd == "catalog":
        # Full machine-readable view.
        out = {
            "auth_dir": str(auth_dir()),
            "known": KNOWN_SITES,
            "saved": list_saved_sites(),
        }
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(_main(sys.argv[1:]))
