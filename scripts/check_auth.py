#!/usr/bin/env python
"""
check_auth.py — Vérifie la fraîcheur des sessions ATS chargées.

Pour chaque session canonique sauvegardée (cf. `services.auth_store`), navigue
vers une URL "réservée aux connectés" dans le Chrome de l'agent et vérifie
qu'un marqueur de connexion est présent. Si KO, EMIT un signal humain clair
et marque le site indisponible dans credentials_manager (`should_attempt_login`
retournera False → l'agent NE TENTE PAS de se relogger).

Aucun login automatique. Jamais.

Usage :
  py scripts/check_auth.py --agent claude-1            # tous les sites saved
  py scripts/check_auth.py --agent claude-1 --site wttj
  py scripts/check_auth.py --agent claude-1 --json     # sortie machine

Exit code :
  0 = tous OK
  1 = au moins un site expiré / manquant
  2 = erreur de configuration
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.apply_locks import agent_session, detect_agent
from services.auth_store import (
    KNOWN_SITES,
    auth_path,
    list_known_sites,
    list_saved_sites,
)

PW_CLI = os.environ.get(
    "PLAYWRIGHT_CLI",
    r"playwright-cli",
)


def _navigate_and_snapshot(session: str, url: str, *, timeout: int = 20) -> str:
    """Navigate the playwright-cli `session` to `url` and return the snapshot
    text. Returns empty string on failure. Replace this function in tests."""
    js = (
        f"async page => {{ "
        f"  try {{ await page.goto('{url}', "
        f"        {{waitUntil:'domcontentloaded', timeout:{timeout * 1000}}}); }} "
        f"  catch(e) {{}} "
        f"}}"
    )
    try:
        subprocess.run(
            [PW_CLI, f"-s={session}", "run-code", js],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout + 5,
        )
        snap = subprocess.run(
            [PW_CLI, f"-s={session}", "snapshot"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10,
        )
        return snap.stdout or ""
    except (subprocess.TimeoutExpired, OSError) as e:
        return f"[CHECK-AUTH-ERROR] {e}"


def check_session(
    site: str,
    agent: str,
    *,
    navigator=None,
) -> dict:
    """Returns a dict {site, status, message, marker_seen, file_present}.

    status:
      'ok'      — marker found in the live page
      'expired' — file present + navigation OK but marker not found
      'missing' — `spotter/auth/<site>.json` does not exist
      'unknown' — site not in KNOWN_SITES (no check_url to probe)
      'error'   — navigation/playwright-cli error
    """
    meta = KNOWN_SITES.get(site)
    if not meta:
        return {"site": site, "status": "unknown",
                "message": f"site '{site}' absent de KNOWN_SITES",
                "marker_seen": False, "file_present": False}

    f = auth_path(site)
    if not f.is_file():
        return {"site": site, "status": "missing",
                "message": (f"spotter/auth/{site}.json absent — "
                            f"lance: py scripts/refresh_auth.py --site {site}"),
                "marker_seen": False, "file_present": False}

    nav = navigator if navigator is not None else _navigate_and_snapshot
    session = agent_session(agent, "wttj")
    snapshot = nav(session, meta["check_url"])

    if isinstance(snapshot, str) and snapshot.startswith("[CHECK-AUTH-ERROR]"):
        return {"site": site, "status": "error", "message": snapshot,
                "marker_seen": False, "file_present": True}

    marker = meta["check_marker"]
    seen = marker.lower() in (snapshot or "").lower()
    if seen:
        return {"site": site, "status": "ok",
                "message": f"connecté ({marker})",
                "marker_seen": True, "file_present": True}

    return {
        "site": site, "status": "expired",
        "message": (f"⚠  session {site} expirée — marqueur '{marker}' absent "
                    f"de {meta['check_url']}.\n"
                    f"     Lance: py scripts/refresh_auth.py --site {site} "
                    f"puis relance start_agent.ps1 {agent}"),
        "marker_seen": False, "file_present": True,
    }


def _mark_unavailable(site: str, status_label: str) -> None:
    """Best-effort: marque le domaine du site dans credentials_manager pour que
    `should_attempt_login` retourne False. L'agent saute le site, ne tente
    PAS de se relogger automatiquement."""
    try:
        from services.credentials_manager import creds
        meta = KNOWN_SITES.get(site)
        if not meta:
            return
        creds.set(
            meta["domain"],
            status="needs_human_refresh",
            notes=f"[{datetime.now().strftime('%Y-%m-%d %H:%M')}] "
                  f"check_auth: {status_label} — refresh manuel requis "
                  f"(py scripts/refresh_auth.py --site {site})",
        )
    except Exception:
        pass


def check_all(agent: str, *, navigator=None) -> list[dict]:
    """Check every site that has a canonical saved file."""
    saved = list_saved_sites()
    results: list[dict] = []
    for site in saved:
        r = check_session(site, agent, navigator=navigator)
        results.append(r)
        if r["status"] in ("expired", "missing"):
            _mark_unavailable(site, r["status"])
    return results


def _print_human(results: list[dict]) -> None:
    if not results:
        print("[check-auth] Aucune session sauvegardée. "
              "Lance: py scripts/refresh_auth.py --all")
        return
    width = max(len(r["site"]) for r in results) + 2
    for r in results:
        emoji = {"ok": "✓", "expired": "⚠", "missing": "✗",
                 "error": "?", "unknown": "?"}.get(r["status"], "?")
        print(f"  {emoji} {r['site']:<{width}} [{r['status']:8s}] {r['message']}")
    n_ok = sum(1 for r in results if r["status"] == "ok")
    n_ko = len(results) - n_ok
    print(f"\n[check-auth] {n_ok} OK / {n_ko} à rafraîchir")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent", default="",
                        help="Agent (claude-1, codex, ...). "
                             "Sinon APPLY_AGENT ou auto.")
    parser.add_argument("--site", default="",
                        help="Limite la vérification à un seul site")
    parser.add_argument("--json", action="store_true",
                        help="Sortie machine-readable")
    args = parser.parse_args()

    agent = detect_agent(args.agent or None)

    if args.site:
        results = [check_session(args.site, agent)]
        if results[0]["status"] in ("expired", "missing"):
            _mark_unavailable(args.site, results[0]["status"])
    else:
        results = check_all(agent)

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        _print_human(results)

    return 0 if all(r["status"] == "ok" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
