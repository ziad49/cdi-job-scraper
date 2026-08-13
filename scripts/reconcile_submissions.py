#!/usr/bin/env python
"""
reconcile_submissions.py — réconciliation hors chemin chaud.

NE DOIT JAMAIS être appelé depuis la barrière ni un envoi en cours. C'est
un outil d'audit : il scanne Gmail à la recherche d'accusés de réception et
flague les `submissions` qui sont 'submitted' depuis > N heures sans avoir été
réconciliées par `pipeline.py applied`.

Output :
  - JSON sur stdout : {pending: [...], possibly_confirmed: [...]}
  - Code 0 si tout va bien, 1 si pendings critiques (> max_age)

Usage:
  python scripts/reconcile_submissions.py                       # défaut 24h
  python scripts/reconcile_submissions.py --hours 48
  python scripts/reconcile_submissions.py --hours 24 --apply    # marque comme confirmed les matches
  python scripts/reconcile_submissions.py --dry-run             # n'écrit rien

Reconciliation heuristics :
  - Pour chaque submission 'submitted', cherche dans Gmail les mails reçus
    APRÈS submitted_at dont le from: contient le nom d'entreprise, ou dont le
    subject contient "candidature" + nom d'entreprise. Si trouvé → confirmed.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Importable from the repo root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.submissions import (
    get_submission,
    list_pending_confirmation,
    mark_confirmed,
)


def _normalize(s: str) -> str:
    return "".join(c.lower() for c in (s or "") if c.isalnum())


def _gmail_lookup(entreprise: str, since_ts: float):
    """Return Gmail messages received after `since_ts` whose subject or sender
    contains the entreprise name. Best-effort; returns [] on Gmail config
    issues (no credentials, no network) so the script can run offline."""
    try:
        from services.gmail_reader import search_messages
    except Exception:
        return []
    needle = _normalize(entreprise)
    if not needle:
        return []
    try:
        msgs = search_messages(
            since=time.strftime("%d-%b-%Y", time.gmtime(since_ts)),
            limit=200,
        )
    except Exception:
        return []
    out = []
    for m in msgs:
        haystack = _normalize(m.subject) + " " + _normalize(m.sender)
        if needle in haystack:
            out.append({"uid": m.uid, "subject": m.subject, "sender": m.sender,
                        "date": m.date.isoformat() if hasattr(m.date, "isoformat") else str(m.date)})
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=24.0,
                        help="Seuil d'âge minimum (heures). Défaut: 24h.")
    parser.add_argument("--apply", action="store_true",
                        help="Marque comme confirmed les submissions matchées par Gmail.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Ne pas écrire en DB, juste rapporter.")
    args = parser.parse_args()

    pending = list_pending_confirmation(older_than_hours=args.hours)
    report = {"threshold_hours": args.hours, "pending": [], "possibly_confirmed": [],
              "reconciled": 0}

    for sub in pending:
        ent = sub.get("entreprise", "")
        matches = _gmail_lookup(ent, sub.get("submitted_at", 0)) if ent else []
        item = {"page_id": sub["page_id"], "entreprise": ent,
                "poste": sub.get("poste", ""), "agent": sub.get("agent", ""),
                "submitted_at": sub.get("submitted_at"), "matches": matches}
        if matches:
            report["possibly_confirmed"].append(item)
            if args.apply and not args.dry_run:
                verdict = mark_confirmed(
                    page_id=sub["page_id"],
                    agent=sub.get("agent", ""),
                    entreprise=ent,
                    poste=sub.get("poste", ""),
                    url=sub.get("url", ""),
                    ats_type=sub.get("ats_type", ""),
                    cv_kind=sub.get("cv_kind", ""),
                )
                item["reconcile_verdict"] = verdict
                if verdict == "updated":
                    report["reconciled"] += 1
        else:
            report["pending"].append(item)

    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    sys.exit(0 if not report["pending"] else 1)


if __name__ == "__main__":
    main()
