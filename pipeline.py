"""
pipeline.py — CLI pour le pipeline de candidature.

Utilisé par Claude Code au lieu de one-liners Python inline.
Usage :
    python pipeline.py list [--limit N]
    python pipeline.py desc <page_id>
    python pipeline.py ldm <entreprise> <poste> [--ville VILLE] [--page-id PAGE_ID]
    python pipeline.py status <page_id> <new_status>
    python pipeline.py claim [--agent AGENT] [--json]
"""

import sys
import argparse
import contextlib
import io
import json
from pathlib import Path

# Fail loudly instead of silently replacing application data with "?".
sys.stdout.reconfigure(encoding="utf-8", errors="strict")
sys.stderr.reconfigure(encoding="utf-8", errors="strict")

from dotenv import load_dotenv
load_dotenv()

from services.notion_client import (
    query_offers_by_status,
    update_offer_status,
    _read_page_description,
    get_offer_page,
)
from services.ldm_generator import generate_ldm_for_candidature
from services.offer_description import ensure_notion_page_description
from services.apply_locks import (
    agent_sandbox,
    agent_session,
    agent_cdp_port,
    claim_offer_lock,
    detect_agent,
    list_offer_locks,
    release_offer_lock,
)
from services.error_journal import journaled_cli


def _print_offer(offer: dict, *, agent: str | None = None) -> None:
    resolved_agent = detect_agent(agent)
    print(f"{offer['entreprise']} - {offer['poste'][:80]}")
    print(f"   url: {offer['url']}")
    print(f"   page_id: {offer['page_id']}")
    print(f"   ville: {offer.get('ville', '')}")
    print(f"   agent: {resolved_agent}")
    print(f"   sandbox: {agent_sandbox(resolved_agent)}")
    print(
        "   sessions: "
        f"{agent_session(resolved_agent, 'wttj')}, "
        f"{agent_session(resolved_agent, 'hellowork')}, "
        f"{agent_session(resolved_agent, 'workday')}, "
        f"{agent_session(resolved_agent, 'successfactors')}"
    )


def _claim_payload(offer: dict, *, agent: str, status: str) -> dict:
    resolved_agent = detect_agent(agent)
    return {
        "status": status,
        "agent": resolved_agent,
        "page_id": offer.get("page_id", ""),
        "entreprise": offer.get("entreprise", ""),
        "poste": offer.get("poste", ""),
        "ville": offer.get("ville", ""),
        "url": offer.get("url", ""),
        "sandbox": agent_sandbox(resolved_agent),
        "cdp_port": agent_cdp_port(resolved_agent),
        "sessions": {
            "wttj": agent_session(resolved_agent, "wttj"),
            "hellowork": agent_session(resolved_agent, "hellowork"),
            "workday": agent_session(resolved_agent, "workday"),
            "successfactors": agent_session(resolved_agent, "successfactors"),
        },
    }


@journaled_cli(step="pipeline.list")
def cmd_list(args):
    """List offers with status 'À postuler' (LIFO).

    --archive : list from Archive DB (historique Postulées) instead of Pipeline DB.
    """
    import config
    if getattr(args, "archive", False):
        db_id = config.NOTION_DATABASE_ID
        status_filter = getattr(args, "status", None) or "Postulée"
        offers = query_offers_by_status(status_filter, database_id=db_id)
        header = f"Archive — statut '{status_filter}'"
    else:
        offers = query_offers_by_status('À postuler')
        header = "Pipeline — À postuler"

    print(f"[{header}] {len(offers)} offres")
    for i, o in enumerate(offers[:args.limit]):
        print(f"{i+1}. {o['entreprise']} - {o['poste'][:60]}")
        print(f"   {o['url'][:90]}")
        print(f"   page_id: {o['page_id']}")


@journaled_cli(step="pipeline.claim")
def cmd_claim(args):
    """Claim one unlocked offer for the current agent."""
    agent = detect_agent(args.agent or None)

    excluded_ids = set(getattr(args, "exclude_page_id", None) or [])
    exclude_file = getattr(args, "exclude_file", "") or ""
    if exclude_file:
        path = Path(exclude_file)
        if path.exists():
            excluded_ids.update(
                line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )

    def _run_claim() -> dict:
        own_locks = [
            lock for lock in list_offer_locks()
            if lock.agent == agent and lock.page_id not in excluded_ids
        ]
        if own_locks and not args.next:
            lock = own_locks[0]
            offer = dict(lock.metadata or {})
            offer.setdefault("page_id", lock.page_id)
            offer.setdefault("entreprise", offer.get("entreprise", ""))
            offer.setdefault("poste", offer.get("poste", ""))
            offer.setdefault("ville", offer.get("ville", ""))
            offer.setdefault("url", offer.get("url", ""))
            status = "CLAIMED_EXISTING"
            if args.json:
                return _claim_payload(offer, agent=agent, status=status)
            print(status)
            if lock.metadata:
                _print_offer(lock.metadata, agent=agent)
            else:
                print(f"   page_id: {lock.page_id}")
                print(f"   agent: {agent}")
            return {"status": status}

        # Pre-load every page_id already in the submissions ledger so the
        # claim loop skips them. This closes the "terminal killed between
        # submit and applied" doublon : the gate has registered the row, the
        # lock has since expired, the offer is back in 'À postuler' on
        # Notion (the move happens at `applied`), and a naive claim would
        # re-pick it.
        try:
            from services.submissions import _conn as _sub_conn
            with _sub_conn() as _c:
                _claimed_ids = {row[0] for row in _c.execute(
                    "SELECT page_id FROM submissions"
                ).fetchall()}
        except Exception:
            _claimed_ids = set()

        offers = query_offers_by_status('À postuler')
        scanned = 0
        for offer in offers:
            scanned += 1
            if args.limit and scanned > args.limit:
                break
            if offer["page_id"] in excluded_ids:
                continue
            if offer["page_id"] in _claimed_ids:
                # Already in ledger (submitted or confirmed) → skip silently.
                # The agent can inspect them with `python -m services.submissions pending`.
                continue
            if claim_offer_lock(offer["page_id"], agent=agent, metadata=offer):
                status = "CLAIMED"
                if args.json:
                    return _claim_payload(offer, agent=agent, status=status)
                print(status)
                _print_offer(offer, agent=agent)
                return {"status": status}

        status = "NO_OFFER_AVAILABLE"
        if args.json:
            return {"status": status, "agent": agent}
        print(status)
        sys.exit(2)

    if args.json:
        with contextlib.redirect_stdout(io.StringIO()):
            payload = _run_claim()
        print(json.dumps(payload, ensure_ascii=False))
        if payload.get("status") == "NO_OFFER_AVAILABLE":
            sys.exit(2)
        return

    _run_claim()


@journaled_cli(step="pipeline.desc")
def cmd_desc(args):
    """Print the full description of a Notion page."""
    desc = _read_page_description(args.page_id)
    print(desc if desc else "(no description)")


@journaled_cli(step="pipeline.ldm")
def cmd_ldm(args):
    """Generate LDM for a candidature."""
    desc = ""
    entreprise = args.entreprise
    poste = args.poste
    ville = args.ville or ""

    if args.page_id:
        page = get_offer_page(args.page_id) or {}
        entreprise = entreprise or page.get("entreprise", "")
        poste = poste or page.get("poste", "")
        ville = ville or page.get("ville", "")

        result = ensure_notion_page_description(
            args.page_id,
            url=page.get("url", ""),
            title=poste,
            company=entreprise,
            mark_unavailable=True,
        )
        desc = result.description
        if result.unavailable and not desc:
            print(f"SKIP_PLUS_DISPO: offre indisponible ({result.reason})")
            return
        if result.blocked and not desc:
            print(
                f"WARN: description bloquée par le site ({result.reason}); "
                "LDM générée à partir du titre et de l'entreprise.",
                file=sys.stderr,
            )
        if not desc:
            print(f"WARN: aucune description complete recuperee ({result.reason})", file=sys.stderr)

    pdf, text = generate_ldm_for_candidature(
        entreprise, poste, ville, description=desc
    )
    print(f"PDF: {pdf}")
    print(f"Text: {len(text)} chars")


@journaled_cli(step="pipeline.status")
def cmd_status(args):
    """Update the status of a Notion page.

    For "applied" statuses (Postulée / En attente / Entretien / Refusée / Acceptée),
    delegates to helpers.set_notion_status which also archives CV/LDM, marks the
    tracker, and releases the lock — keeping `pipeline.py status` and
    `pipeline.py applied` behaviourally equivalent.
    """
    from helpers import set_notion_status, _APPLIED_STATUSES
    if args.new_status in _APPLIED_STATUSES:
        try:
            set_notion_status(args.page_id, args.new_status, args.agent or None)
            print("OK")
            return
        except Exception as e:
            print(f"FAILED: {e}")
            return
    ok = update_offer_status(args.page_id, args.new_status)
    if ok and args.new_status != 'À postuler':
        release_offer_lock(args.page_id, agent=args.agent or None, force=True)
    print("OK" if ok else "FAILED")


@journaled_cli(step="pipeline.applied")
def cmd_applied(args):
    """Réconciliateur post-envoi. Idempotent.

    Le compteur est désormais incrémenté à la barrière (`pre_submit_gate.py`)
    AVANT le submit. Cette commande sert à :
      1. Ledger: passer la ligne `submissions` de status='submitted' à 'confirmed'
         (UPDATE). Si la ligne manque — cas d'un submit qui a bypassé la barrière
         via `--force` — elle est CRÉÉE avec status='confirmed' pour que les
         totaux restent corrects.
      2. Notion: statut → "En attente" (par défaut), bascule vers la vue Archive.
      3. Archive: copie CV + LDM dans `applied/YYYY-MM-DD/{Entreprise}/`.
      4. Lock: release `.apply-locks/<page_id>.json`.

    Toutes les sous-étapes sont idempotentes — relancer la même commande ne
    duplique rien.
    """
    from helpers import set_notion_status
    from services.submissions import mark_confirmed, get_submission

    page_id = args.page_id
    # NOTION 4-PAGES RULE: page DB "Postulé" → libellé unique "Postulée".
    # Bannis : "En attente", "Faisable à la main", etc. Voir memory feedback_notion_4_pages.
    status = args.status or "Postulée"
    agent = args.agent or None
    print(f"[APPLIED] page_id={page_id} status={status} agent={agent or 'auto'}")

    # 1. Reconcile the ledger first (cheap, local). Even if Notion is down
    #    later, the count remains correct.
    prior = get_submission(page_id) or {}
    try:
        verdict = mark_confirmed(
            page_id=page_id,
            agent=prior.get("agent") or (agent or ""),
            entreprise=prior.get("entreprise", ""),
            poste=prior.get("poste", ""),
            url=prior.get("url", ""),
            ats_type=prior.get("ats_type", ""),
            cv_kind=prior.get("cv_kind", ""),
        )
        if verdict == "created":
            print(f"[APPLIED] ledger: WARN no prior gate row — created as confirmed "
                  f"(submit bypassed gate? counted to keep totals correct)")
        else:
            print(f"[APPLIED] ledger: {verdict} → confirmed")
    except Exception as e:
        from services.error_journal import log_error
        log_error(e, agent=agent, page_id=page_id, step="pipeline.applied.ledger")
        print(f"[APPLIED] ledger: WARN {e} (Notion path still attempted)")

    # 2-4. Notion + archive + lock release (existing logic).
    try:
        set_notion_status(page_id, status, agent)
        print(f"[APPLIED] Notion + archive + lock release : OK")
    except Exception as e:
        from services.error_journal import log_error
        log_error(e, agent=agent or None, page_id=page_id,
                  step="pipeline.applied",
                  extra={"status": status})
        print(f"[APPLIED] FAILED: {e}")
        exc = SystemExit(1)
        exc._already_journaled = True  # avoid double-log via decorator
        raise exc


@journaled_cli(step="pipeline.release")
def cmd_release(args):
    """Release a local offer lock."""
    ok = release_offer_lock(args.page_id, agent=args.agent or None, force=args.force)
    print("OK" if ok else "FAILED")


@journaled_cli(step="pipeline.locks")
def cmd_locks(args):
    """List active local offer locks."""
    locks = list_offer_locks()
    if not locks:
        print("NO_LOCKS")
        return
    for lock in locks:
        print(f"{lock.page_id} | {lock.agent} | {int(lock.age_seconds)}s | {lock.created_at_iso}")
        if lock.metadata:
            print(f"   {lock.metadata.get('entreprise', '')} - {lock.metadata.get('poste', '')[:80]}")


def main():
    parser = argparse.ArgumentParser(description="Candidature pipeline CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    # list
    p_list = sub.add_parser("list", help="List offers to apply to")
    p_list.add_argument("--limit", type=int, default=10)
    p_list.add_argument("--archive", action="store_true",
                        help="List from Archive DB (historique Postulées) instead of Pipeline")
    p_list.add_argument("--status", default=None,
                        help="Status filter when using --archive (default: Postulée)")

    # claim
    p_claim = sub.add_parser("claim", help="Claim one unlocked offer for this agent")
    p_claim.add_argument("--agent", default="", help="Agent name: codex, claude, or solo")
    p_claim.add_argument("--limit", type=int, default=200, help="Max offers to scan")
    p_claim.add_argument("--next", action="store_true", help="Claim a new offer even if this agent already has a lock")
    p_claim.add_argument("--json", action="store_true", help="Emit machine-readable JSON instead of human text")
    p_claim.add_argument("--exclude-page-id", action="append", default=[],
                         help="Skip this Notion page_id (repeatable; useful for one batch)")
    p_claim.add_argument("--exclude-file", default="",
                         help="Text file containing one page_id per line to skip")

    # desc
    p_desc = sub.add_parser("desc", help="Get offer description")
    p_desc.add_argument("page_id")

    # ldm
    p_ldm = sub.add_parser("ldm", help="Generate LDM")
    p_ldm.add_argument("entreprise")
    p_ldm.add_argument("poste")
    p_ldm.add_argument("--ville", default="")
    p_ldm.add_argument("--page-id", default="")

    # status
    p_status = sub.add_parser("status", help="Update Notion status")
    p_status.add_argument("page_id")
    p_status.add_argument("new_status")
    p_status.add_argument("--agent", default="", help="Agent name for local lock release")

    # applied — one command, post-submit (Notion + archive + tracker + lock release)
    p_app = sub.add_parser(
        "applied",
        help="Post-envoi : statut Notion + dossier applied/ + tracker + lock (idempotent)",
    )
    p_app.add_argument("page_id")
    # NOTION 4-PAGES RULE (memory feedback_notion_4_pages): page DB Postulé → libellé unique "Postulée".
    p_app.add_argument("--status", default="Postulée",
                       choices=["Postulée", "Refusée", "Expirée"])
    p_app.add_argument("--agent", default="", help="Agent name: codex, claude, or solo")

    # release
    p_release = sub.add_parser("release", help="Release a local offer lock")
    p_release.add_argument("page_id")
    p_release.add_argument("--agent", default="", help="Agent name")
    p_release.add_argument("--force", action="store_true")

    # locks
    sub.add_parser("locks", help="List local offer locks")

    args = parser.parse_args()

    cmds = {
        "list": cmd_list,
        "claim": cmd_claim,
        "desc": cmd_desc,
        "ldm": cmd_ldm,
        "status": cmd_status,
        "applied": cmd_applied,
        "release": cmd_release,
        "locks": cmd_locks,
    }
    cmds[args.command](args)


if __name__ == "__main__":
    main()
