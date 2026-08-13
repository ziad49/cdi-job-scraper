"""Helper pour sauvegarder/recharger les sessions ATS pré-loggées.

Inspiré du repo Gael Le Reun : `spotter/auth/*.json` contient les cookies+localStorage
de chaque ATS où Prénom est loggué. Une fois sauvegardé, on peut recharger via state-load
au lieu de re-login à chaque session.

Workflow d'utilisation :
  1. (Manuel) Login sur l'ATS dans le browser claude-wttj
  2. py -3 scripts/save_ats_session.py --site hellowork
     → sauvegarde dans spotter/auth/hellowork.json
  3. (Plus tard) py -3 scripts/save_ats_session.py --site hellowork --load
     → recharge la session dans claude-wttj

Sites supportés (pré-définis) :
  hellowork, wttj, apec, indeed, linkedin, talentsoft, icims, lever, lumesse,
  smartrecruiters, workday-thales, successfactors

Usage:
    py -3 scripts/save_ats_session.py --list                # affiche le state des sessions
    py -3 scripts/save_ats_session.py --site hellowork      # save (default)
    py -3 scripts/save_ats_session.py --site wttj --load    # load
    py -3 scripts/save_ats_session.py --site indeed --session claude-wttj
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
AUTH_DIR = ROOT / "spotter" / "auth"
AUTH_DIR.mkdir(parents=True, exist_ok=True)

PW_CLI = os.environ.get("PLAYWRIGHT_CLI") or r"playwright-cli"

# Site → URL de login (pour memo manuel)
SITE_LOGIN_URLS = {
    "hellowork":       "https://www.hellowork.com/fr-fr/candidat/connexion.html",
    "wttj":            "https://www.welcometothejungle.com/fr/users/login",
    "apec":            "https://www.apec.fr/candidat/recherche-emploi/connexion.html",
    "indeed":          "https://secure.indeed.com/account/login",
    "linkedin":        "https://www.linkedin.com/login",
    "talentsoft":      "https://*-career.talent-soft.com/my-account/log-in.aspx",
    "icims":           "https://careers-*.icims.com/jobs/sign_in",
    "lever":           "https://*.lever.co/",
    "lumesse":         "https://*.recruitmentplatform.com/",
    "smartrecruiters": "https://jobs.smartrecruiters.com/",
    "workday-thales":  "https://thales.wd3.myworkdayjobs.com/Careers",
    "successfactors":  "https://career5.successfactors.eu/",
    "softy":           "https://*.softy.pro/",
    "adequasys":       "https://*-emploi.adequasys.com/",
}


def list_sessions() -> None:
    print(f"[STATE] Auth files in {AUTH_DIR}:\n")
    files = sorted(AUTH_DIR.glob("*.json"))
    if not files:
        print("  (aucun) — fais le login + py -3 scripts/save_ats_session.py --site <site>")
        return
    for f in files:
        size_kb = f.stat().st_size / 1024
        mtime = f.stat().st_mtime
        from datetime import datetime
        date = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        print(f"  {f.name:30s}  {size_kb:>6.1f} KB  {date}")


def save_session(site: str, playwright_session: str) -> None:
    out_path = AUTH_DIR / f"{site}.json"
    print(f"[SAVE] Saving {playwright_session} state → {out_path}")
    proc = subprocess.run(
        [PW_CLI, f"-s={playwright_session}", "state-save", str(out_path)],
        capture_output=True, text=True, timeout=30,
        encoding="utf-8", errors="replace",
    )
    if proc.returncode == 0:
        print(f"  ✅ Saved ({out_path.stat().st_size / 1024:.1f} KB)")
        print(f"  Login URL for re-login next time: {SITE_LOGIN_URLS.get(site, '?')}")
    else:
        print(f"  ❌ Save failed")
        print(f"  stdout: {proc.stdout[-500:]}")
        print(f"  stderr: {proc.stderr[-300:]}")


def load_session(site: str, playwright_session: str) -> None:
    in_path = AUTH_DIR / f"{site}.json"
    if not in_path.exists():
        print(f"[ERR] {in_path} n'existe pas. Save d'abord.")
        sys.exit(1)
    print(f"[LOAD] Loading {in_path} → {playwright_session}")
    proc = subprocess.run(
        [PW_CLI, f"-s={playwright_session}", "state-load", str(in_path)],
        capture_output=True, text=True, timeout=30,
        encoding="utf-8", errors="replace",
    )
    if proc.returncode == 0:
        print(f"  ✅ Loaded")
    else:
        print(f"  ❌ Load failed: {proc.stderr[-300:]}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", help="ATS site shortname (hellowork, wttj, indeed, etc.)")
    parser.add_argument("--load", action="store_true", help="Load au lieu de save")
    parser.add_argument("--list", action="store_true", help="Liste les sessions sauvegardées")
    parser.add_argument("--session", default="claude-wttj", help="playwright-cli session (default: claude-wttj)")
    args = parser.parse_args()

    if args.list:
        list_sessions()
        return

    if not args.site:
        print("[ERR] --site requis (ex: --site hellowork)")
        print(f"Sites supportés: {', '.join(SITE_LOGIN_URLS)}")
        sys.exit(1)

    if args.load:
        load_session(args.site, args.session)
    else:
        save_session(args.site, args.session)


if __name__ == "__main__":
    main()
