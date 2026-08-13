#!/usr/bin/env python
"""
refresh_auth.py — Rituel humain de rafraîchissement (détection automatique).

⚠ AUCUN LOGIN AUTOMATIQUE. Le script :
  1. Ouvre `login_url` dans un Chrome visible.
  2. POLL la page (snapshot toutes les `poll_interval` secondes) à la
     recherche du `check_marker` du site (nom ou email de Prénom).
  3. Dès que le marqueur est détecté = le user s'est connecté →
     `state-save` dans `spotter/auth/<site>.json` (canonique).
  4. Si timeout `timeout_seconds` atteint sans détection → AUCUNE sauvegarde
     (pour ne pas écraser une session valide par un état déconnecté).

Le user se logge à la main dans la fenêtre (2FA/captcha/OAuth inclus).
Le script ne remplit RIEN, ne clique RIEN, ne tape AUCUN identifiant.

Usage :
  py scripts/refresh_auth.py --site wttj
  py scripts/refresh_auth.py --all                     # itère KNOWN_SITES
  py scripts/refresh_auth.py --site indeed --timeout 240
  py scripts/refresh_auth.py --list-known
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.auth_store import KNOWN_SITES, auth_path, list_known_sites

PW_CLI = os.environ.get(
    "PLAYWRIGHT_CLI",
    r"playwright-cli",
)


def _pw(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """Wrap playwright-cli call. Replaced in tests."""
    return subprocess.run(
        [PW_CLI, *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
    )


def _now() -> float:
    """Replaced in tests with a deterministic clock."""
    return time.time()


def _sleep(seconds: float) -> None:
    """Replaced in tests to skip real sleeping."""
    time.sleep(seconds)


def refresh_one(
    site: str,
    session: str | None = None,
    *,
    timeout_seconds: int = 180,
    poll_interval: float = 5.0,
    progress_every: float = 15.0,
) -> bool:
    """Open site's login URL in headed Chrome, poll the snapshot for the
    site's check_marker, save state when found. Returns True on success."""
    meta = KNOWN_SITES.get(site)
    if not meta:
        print(f"[ERR] Site inconnu : {site}. Voir --list-known.", file=sys.stderr)
        return False

    sess = session or f"refresh-{site}"
    login_url = meta["login_url"]
    marker = meta["check_marker"]
    out = auth_path(site)
    out.parent.mkdir(parents=True, exist_ok=True)

    print()
    print("═" * 72)
    print(f"  REFRESH AUTH — {site}")
    print("═" * 72)
    print(f"  Login URL    : {login_url}")
    print(f"  Marqueur     : '{marker}'")
    print(f"  Save target  : {out}")
    print(f"  Session      : {sess}")
    print(f"  Timeout      : {timeout_seconds}s  (poll toutes les {poll_interval:.0f}s)")
    print("═" * 72)
    print()
    print(">>> Connecte-toi sur " + site + " dans la fenêtre Chrome, "
          "je détecte automatiquement <<<")
    print()

    # 1) Open the login page in a visible Chrome.
    try:
        proc = _pw(f"-s={sess}", "open", login_url, "--headed", timeout=30)
    except subprocess.TimeoutExpired:
        print("[refresh] WARN : `open` a timeout — Chrome peut être bloqué")
        proc = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="")
    if proc.returncode != 0:
        # The window may have opened anyway (open is sometimes noisy).
        print(f"[refresh] WARN : open returncode={proc.returncode}. "
              f"Si la fenêtre est ouverte, on continue.")

    # 2) Poll for the marker.
    print(f"[refresh] J'attends ta connexion... (poll {poll_interval:.0f}s, "
          f"timeout {timeout_seconds}s)")
    start = _now()
    deadline = start + timeout_seconds
    last_progress = start
    marker_lower = marker.lower()

    while True:
        try:
            snap = _pw(f"-s={sess}", "snapshot", timeout=15)
        except subprocess.TimeoutExpired:
            snap = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="")

        haystack = (snap.stdout or "") + (snap.stderr or "")
        if marker_lower in haystack.lower():
            elapsed = int(_now() - start)
            print(f"[refresh] ✓ Marqueur '{marker}' détecté après {elapsed}s — sauvegarde...")
            break

        now = _now()
        if now >= deadline:
            print(f"[refresh] ⚠ Timeout : {timeout_seconds}s sans détecter "
                  f"'{marker}' sur {site}.")
            print("[refresh]   AUCUNE sauvegarde (session précédente préservée).")
            print(f"[refresh]   Si tu étais loggué, c'est que le marker n'est "
                  f"pas visible sur la page courante.")
            print(f"[refresh]   Relance avec --site {site} et navigue sur ton compte/profil "
                  f"avant le timeout.")
            return False

        if now - last_progress >= progress_every:
            remaining = int(deadline - now)
            print(f"[refresh]   ⏳ pas encore détecté, {remaining}s restants...")
            last_progress = now

        _sleep(poll_interval)

    # 3) Save the storage state.
    try:
        save = _pw(f"-s={sess}", "state-save", str(out), timeout=30)
    except subprocess.TimeoutExpired:
        save = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="timeout")
    if save.returncode != 0:
        print(f"[refresh] ❌ state-save a échoué : {save.stderr[-500:]}", file=sys.stderr)
        return False

    if not out.exists():
        print(f"[refresh] ❌ {out} n'a pas été créé.", file=sys.stderr)
        return False

    size_kb = out.stat().st_size / 1024
    n_cookies = _count_cookies(out)
    print(f"[refresh] ✓ {out.name} sauvegardé ({size_kb:.1f} KB, {n_cookies} cookies)")
    # Optionnel : fermer la session de refresh (Chrome continue à tourner).
    try:
        _pw(f"-s={sess}", "close", timeout=10)
    except subprocess.TimeoutExpired:
        pass
    return True


def _count_cookies(path: Path) -> int:
    """Best-effort cookie count from a saved storage_state."""
    import json
    try:
        return len(json.loads(path.read_text(encoding="utf-8")).get("cookies", []))
    except Exception:
        return -1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", help="Site à rafraîchir (ex: wttj, hellowork)")
    parser.add_argument("--all", action="store_true",
                        help="Itère sur tous les sites de KNOWN_SITES")
    parser.add_argument("--session", default="",
                        help="Override la session playwright-cli (par défaut: refresh-<site>)")
    parser.add_argument("--timeout", type=int, default=180,
                        help="Timeout en secondes (défaut: 180)")
    parser.add_argument("--poll", type=float, default=5.0,
                        help="Intervalle de poll en secondes (défaut: 5)")
    parser.add_argument("--list-known", action="store_true",
                        help="Liste les sites connus + leurs URLs de login")
    args = parser.parse_args()

    if args.list_known:
        print("Sites connus dans le catalogue (services.auth_store.KNOWN_SITES) :")
        for site in list_known_sites():
            meta = KNOWN_SITES[site]
            print(f"  {site:18s}  login = {meta['login_url']}")
            print(f"  {'':18s}  marker = '{meta['check_marker']}'")
        return 0

    if not args.site and not args.all:
        parser.print_help()
        return 2

    if args.all:
        ok, ko = [], []
        for site in list_known_sites():
            success = refresh_one(
                site,
                session=args.session or None,
                timeout_seconds=args.timeout,
                poll_interval=args.poll,
            )
            (ok if success else ko).append(site)
        print()
        print(f"[refresh] OK    : {', '.join(ok) or '(aucun)'}")
        print(f"[refresh] échec : {', '.join(ko) or '(aucun)'}")
        return 0 if not ko else 1

    success = refresh_one(
        args.site,
        session=args.session or None,
        timeout_seconds=args.timeout,
        poll_interval=args.poll,
    )
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
