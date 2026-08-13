#!/usr/bin/env python
"""
save_auth.py — wrapper agent-aware au-dessus de save_ats_session.py.

À lancer JUSTE APRÈS un login manuel réussi (cf. règle AGENTS.md). Sauvegarde
le storage_state actuel du Chrome de l'agent dans `spotter/auth/<site>.json`
(canonique). Pas d'argument `--session` à mémoriser — le bon nom de session
playwright-cli est dérivé de l'agent.

Usage :
  py scripts/save_auth.py --site wttj --agent claude-1
  py scripts/save_auth.py --site indeed                # APPLY_AGENT pris si défini

C'est le filet rapide à coupler avec la règle AGENTS.md :
    « après tout login réussi, lance immédiatement save-auth --site <site> ».
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.apply_locks import agent_session, detect_agent
from services.auth_store import KNOWN_SITES, auth_path, list_known_sites
from scripts.save_ats_session import save_session


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", required=True,
                        help=f"Site à sauvegarder (parmi : {', '.join(list_known_sites())})")
    parser.add_argument("--agent", default="",
                        help="Agent (claude-1, codex, ...). Sinon APPLY_AGENT ou auto.")
    parser.add_argument("--session", default="",
                        help="Override le nom de la session playwright-cli "
                             "(par défaut : <agent>-wttj — le Chrome de l'agent)")
    args = parser.parse_args()

    if args.site not in KNOWN_SITES:
        print(f"[ERR] Site inconnu : {args.site}", file=sys.stderr)
        print(f"      Sites connus : {', '.join(list_known_sites())}", file=sys.stderr)
        return 2

    agent = detect_agent(args.agent or None)
    sess = args.session or agent_session(agent, "wttj")
    out = auth_path(args.site)

    print(f"[save-auth] site={args.site}  agent={agent}  session={sess}")
    print(f"[save-auth] target = {out}")
    save_session(args.site, sess)

    if out.exists():
        size_kb = out.stat().st_size / 1024
        print(f"[save-auth] OK : {out.name} ({size_kb:.1f} KB)")
        return 0
    print(f"[save-auth] WARN : {out} n'existe pas après l'appel", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
