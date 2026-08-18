#!/usr/bin/env python
"""
Helpers réutilisables pour le pipeline de candidatures.
Usage CLI:
  python helpers.py ldm <entreprise> <poste> [--ville <ville>] [--page-id <page_id>]
  python helpers.py otp [<sender_pattern>]
  python helpers.py url <page_id>
  python helpers.py ldm-json              # print LDM as JSON string for run-code
"""
import sys
import os
import json
import re
import imaplib
import email as emaillib
import argparse
from pathlib import Path

sys.path.insert(0, ".")

from dotenv import load_dotenv
load_dotenv()

from services.apply_locks import agent_sandbox, release_offer_lock

_APPLIED_STATUSES = {"Postulée", "En attente", "Entretien", "Refusée", "Acceptée"}
PROJECT_ROOT = Path(__file__).resolve().parent


def get_playwright_sandbox(agent: str | None = None) -> str:
    return agent_sandbox(agent)


def get_ldm_text_file(agent: str | None = None) -> str:
    return os.path.join(get_playwright_sandbox(agent), "ldm_text.txt")

GMAIL_USER = os.environ.get("GMAIL_USER") or os.environ.get("CANDIDATE_EMAIL", "")
GMAIL_PASS = os.environ.get("GMAIL_APP_PASSWORD", "")
NOTION_API_KEY = os.environ.get("NOTION_API_KEY", "")
NOTION_VERSION = "2022-06-28"


# ─── LDM ──────────────────────────────────────────────────────────────────────

def generate_and_save_ldm(
    entreprise: str,
    poste: str,
    ville: str = "",
    page_id: str = "",
    agent: str | None = None,
) -> str:
    """Génère la LDM et sauvegarde le texte dans .playwright-cli/ldm_text.txt.
    Retourne le texte de la lettre."""
    from services.ldm_generator import generate_ldm_for_candidature
    desc = ""
    if page_id:
        from services.notion_client import get_offer_page
        from services.offer_description import ensure_notion_page_description

        page = get_offer_page(page_id) or {}
        result = ensure_notion_page_description(
            page_id,
            url=page.get("url", ""),
            title=poste or page.get("poste", ""),
            company=entreprise or page.get("entreprise", ""),
            mark_unavailable=True,
        )
        if result.unavailable and not result.description:
            raise RuntimeError(f"SKIP_PLUS_DISPO: offre indisponible ({result.reason})")
        desc = result.description

    sandbox = get_playwright_sandbox(agent)
    ldm_text_file = get_ldm_text_file(agent)
    os.makedirs(sandbox, exist_ok=True)
    _, text = generate_ldm_for_candidature(entreprise, poste, ville, description=desc)
    with open(ldm_text_file, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"[LDM] Sauvegardé ({len(text)} chars) → {ldm_text_file}", file=sys.stderr)
    return text


def get_ldm_json(agent: str | None = None) -> str:
    """Lit ldm_text.txt et retourne la valeur JSON (pour run-code playwright)."""
    with open(get_ldm_text_file(agent), encoding="utf-8") as f:
        # ASCII JSON escapes are deliberate transport encoding, not text loss.
        # JavaScript reconstructs the original Unicode string exactly.
        return json.dumps(f.read(), ensure_ascii=True)


def _normalized_filename_stem(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def cleanup_stale_cv_copies(
    sandbox: str | Path,
    configured_cv: str | Path | None,
    candidate_full_name: str = "",
) -> list[Path]:
    """Remove only obsolete CV PDFs from a Playwright runtime sandbox.

    LDMs, plaquettes and unrelated PDF documents are preserved. The configured
    source is never a deletion target because only direct children of a
    validated ``.playwright-cli-*`` directory under PROJECT_ROOT are scanned.
    """
    sandbox_path = Path(sandbox).resolve()
    project_root = PROJECT_ROOT.resolve()
    if project_root not in sandbox_path.parents:
        raise ValueError(f"Sandbox hors workspace refusé: {sandbox_path}")
    if not (
        sandbox_path.name == ".playwright-cli"
        or sandbox_path.name.startswith(".playwright-cli-")
    ):
        raise ValueError(f"Répertoire runtime Playwright invalide: {sandbox_path}")
    if not sandbox_path.exists():
        return []

    configured_path = Path(configured_cv).resolve() if configured_cv else None
    configured_name = configured_path.name.casefold() if configured_path else ""
    source_exists = bool(configured_path and configured_path.is_file())
    candidate_stem = _normalized_filename_stem(candidate_full_name)
    removed = []

    for pdf_path in sandbox_path.glob("*.pdf"):
        name_lower = pdf_path.name.casefold()
        stem_normalized = _normalized_filename_stem(pdf_path.stem)
        looks_like_cv = bool(
            re.search(r"(^|[^a-z])cv([^a-z]|$)", name_lower)
            or (candidate_stem and stem_normalized == candidate_stem)
        )
        if not looks_like_cv:
            continue
        is_current_name = name_lower == configured_name
        if is_current_name and source_exists:
            continue
        # Defensive identity check even though configured_cv is outside the
        # sandbox in normal operation.
        if configured_path and pdf_path.resolve() == configured_path:
            continue
        pdf_path.unlink()
        removed.append(pdf_path)
        print(f"[CLEAN] Ancien CV supprimé : {pdf_path.name}", file=sys.stderr)
    return removed


def copy_files_to_sandbox(entreprise: str, agent: str | None = None) -> None:
    """Copie CV, LDM et Plaquette dans le sandbox playwright-cli de l'agent.

    Tous les chemins sources viennent de `.env` (config.CANDIDATE_*). Les
    fichiers gardent leur nom d'origine dans le sandbox — le nom n'est jamais
    réécrit avec une identité hardcodée.
    """
    import shutil
    import config

    sandbox = get_playwright_sandbox(agent)
    os.makedirs(sandbox, exist_ok=True)

    cv_src = config.CANDIDATE_CV_PATH
    plaquette_src = config.CANDIDATE_PLAQUETTE_PATH
    lettres_dir = config.CANDIDATE_LETTRES_DIR

    cleanup_stale_cv_copies(
        sandbox,
        cv_src,
        config.CANDIDATE_FULL_NAME or "",
    )

    safe_entreprise = re.sub(r"[^\w\s-]", "", entreprise).strip().replace(" ", "_")
    ldm_filename = f"LDM_{config.CANDIDATE_FILENAME_SLUG}.pdf"
    ldm_src = (
        lettres_dir / safe_entreprise / ldm_filename
        if lettres_dir
        else None
    )

    for src in (cv_src, plaquette_src):
        if not src:
            continue
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(sandbox, os.path.basename(src)))
            print(f"[COPY] {os.path.basename(src)}", file=sys.stderr)
        else:
            print(f"[WARN] Fichier manquant : {src}", file=sys.stderr)

    if ldm_src and os.path.exists(ldm_src):
        pdf_bytes = Path(ldm_src).read_bytes()
        if b"/ToUnicode" not in pdf_bytes:
            raise RuntimeError(
                f"LDM PDF non Unicode détectée: {ldm_src}. "
                "Régénérer la LDM avant copie."
            )
        shutil.copy2(ldm_src, os.path.join(sandbox, ldm_filename))
        print(f"[COPY] LDM_{entreprise}", file=sys.stderr)
    elif ldm_src:
        print(f"[WARN] LDM manquante : {ldm_src}", file=sys.stderr)


# ─── NOTION ───────────────────────────────────────────────────────────────────

def get_notion_url(page_id: str) -> str:
    """Récupère l'URL complète d'une offre Notion par page_id."""
    import requests
    headers = {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": NOTION_VERSION,
    }
    r = requests.get(f"https://api.notion.com/v1/pages/{page_id}", headers=headers)
    r.raise_for_status()
    url = r.json()["properties"]["Link"]["url"]
    return url


def set_notion_status(page_id: str, status: str, agent: str | None = None) -> None:
    """Met à jour le statut d'une offre Notion."""
    import requests
    headers = {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }
    payload = {"properties": {"Statut": {"select": {"name": status}}}}
    r = requests.patch(f"https://api.notion.com/v1/pages/{page_id}", headers=headers, json=payload)
    r.raise_for_status()
    if status != "À postuler":
        release_offer_lock(page_id, agent=agent, force=True)
    print(f"[NOTION] {page_id} → {status}", file=sys.stderr)


# ─── GMAIL OTP ────────────────────────────────────────────────────────────────

def get_latest_otp(sender_patterns: list[str] | None = None, max_emails: int = 15) -> str | None:
    """
    Récupère le dernier OTP (6–8 chiffres) depuis Gmail IMAP.
    sender_patterns: liste de sous-chaînes à chercher dans le champ From (insensible à la casse).
    Si None, cherche dans tous les emails récents.

    Filtre les faux positifs (codes couleur CSS comme 383838, 292929) en ne retenant
    que les codes qui apparaissent exactement une fois dans le corps du mail.
    """
    mail = imaplib.IMAP4_SSL("imap.gmail.com")
    mail.login(GMAIL_USER, GMAIL_PASS)
    mail.select("inbox")
    mail.noop()
    _, ids = mail.search(None, "ALL")
    candidates = list(reversed(ids[0].split()[-max_emails:]))

    for uid in candidates:
        _, data = mail.fetch(uid, "(RFC822)")
        msg = emaillib.message_from_bytes(data[0][1])
        from_addr = msg.get("From", "").lower()

        if sender_patterns:
            if not any(p.lower() in from_addr for p in sender_patterns):
                continue

        # Extraire le corps complet (text/plain prioritaire, sinon html)
        body_plain, body_html = "", ""
        for part in msg.walk():
            raw = part.get_payload(decode=True)
            if not raw:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                text = raw.decode(charset, errors="strict")
            except (LookupError, UnicodeDecodeError):
                # An undecodable MIME part is skipped; silently replacing bytes
                # could alter application-related text and hide corruption.
                continue
            ct = part.get_content_type()
            if ct == "text/plain":
                body_plain += text
            elif ct == "text/html":
                body_html += text

        body = body_plain if body_plain.strip() else body_html

        # Compter les occurrences de chaque code 6–8 chiffres
        all_codes = re.findall(r"\b(\d{6,8})\b", body)
        if not all_codes:
            continue

        from collections import Counter
        counts = Counter(all_codes)

        # Priorité 1 : codes qui apparaissent exactement 1 fois (pas des couleurs CSS)
        unique_codes = [c for c in all_codes if counts[c] == 1]
        if unique_codes:
            mail.logout()
            return unique_codes[0]

        # Priorité 2 : fallback sur le premier code (si tout est répété)
        mail.logout()
        return all_codes[0]

    mail.logout()
    return None


# ─── SESSION HANDOFF STATE ────────────────────────────────────────────────────

_APPLY_STATE_DIR = ".apply-state"
_VALID_STEPS = (
    "claimed", "navigated", "availability_checked",
    "ldm_generated", "ats_opened", "form_filling",
    "profile_complete", "screenshot_taken", "submitted",
)


def write_apply_state(
    agent: str,
    *,
    page_id: str = "",
    entreprise: str = "",
    poste: str = "",
    url: str = "",
    ats_type: str = "",
    step: str = "claimed",
    submit_ready: bool = False,
) -> str:
    """Write .apply-state/<agent>.json and shared session.json for handoff."""
    import time
    if step not in _VALID_STEPS:
        raise ValueError(f"step must be one of {_VALID_STEPS}")
    os.makedirs(_APPLY_STATE_DIR, exist_ok=True)
    state = {
        "schema": 1,
        "agent": agent,
        "page_id": page_id,
        "entreprise": entreprise,
        "poste": poste,
        "url": url,
        "ats_type": ats_type,
        "step": step,
        "submit_ready": submit_ready,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if submit_ready:
        from services.utf8_integrity import validate_report_for_state

        utf8_ok, utf8_reason = validate_report_for_state(state)
        if not utf8_ok:
            raise RuntimeError(f"submit_ready refused: {utf8_reason}")
    # Write agent-specific file (for Codex ↔ Claude handoff reads)
    path = os.path.join(_APPLY_STATE_DIR, f"{agent}.json")
    with open(path, "w", encoding="utf-8", errors="strict", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    # Write shared session.json (for pre_submit_gate.py and single-agent resumption)
    shared = os.path.join(_APPLY_STATE_DIR, "session.json")
    with open(shared, "w", encoding="utf-8", errors="strict", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    print(f"[STATE] {path} + session.json → step={step} submit_ready={submit_ready}", file=sys.stderr)
    return path


def read_apply_state(agent: str) -> dict | None:
    """Read .apply-state/<agent>.json; returns None if not found."""
    path = os.path.join(_APPLY_STATE_DIR, f"{agent}.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ─── PLAYWRIGHT HELPERS (print bash snippets) ─────────────────────────────────

def print_fill_ldm_command(session: str, selector: str, agent: str | None = None) -> None:
    """Affiche la commande sûre pour remplir et relire exactement la LDM."""
    resolved_agent = agent or os.environ.get("APPLY_AGENT", "solo")
    state = read_apply_state(resolved_agent) or {}
    page_id = state.get("page_id", "<page_id>")
    print(
        "python helpers.py fill-text "
        f"--agent {resolved_agent} --session {session} --target {json.dumps(selector)} "
        f"--value-file {json.dumps(get_ldm_text_file(resolved_agent))} "
        f"--page-id {page_id} --label motivation"
    )


# ─── CLI ──────────────────────────────────────────────────────────────────────

def cmd_ldm(args):
    ville = args.ville or ""
    try:
        text = generate_and_save_ldm(
            args.entreprise,
            args.poste,
            ville,
            args.page_id or "",
            args.agent or None,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
    if args.copy:
        copy_files_to_sandbox(args.entreprise, args.agent or None)
    print(text)


def cmd_ldm_json(args):
    print(get_ldm_json(args.agent or None))


def cmd_otp(args):
    patterns = args.patterns or None
    code = get_latest_otp(sender_patterns=patterns)
    if code:
        print(code)
    else:
        print("NO_OTP_FOUND", file=sys.stderr)
        sys.exit(1)


def cmd_url(args):
    url = get_notion_url(args.page_id)
    print(url)


def cmd_status(args):
    set_notion_status(args.page_id, args.status, args.agent or None)


def cmd_copy(args):
    copy_files_to_sandbox(args.entreprise, args.agent or None)


def cmd_state_write(args):
    agent = args.agent or os.environ.get("APPLY_AGENT", "solo")
    write_apply_state(
        agent,
        page_id=args.page_id or "",
        entreprise=args.entreprise or "",
        poste=args.poste or "",
        url=args.url or "",
        ats_type=args.ats_type or "",
        step=args.step,
        submit_ready=args.submit_ready,
    )


def cmd_state_read(args):
    agent = args.agent or os.environ.get("APPLY_AGENT", "solo")
    state = read_apply_state(agent)
    if state:
        print(json.dumps(state, ensure_ascii=False, indent=2))
    else:
        print(f"NO_STATE for agent={agent}", file=sys.stderr)
        sys.exit(1)


def _active_page_id(agent: str, explicit_page_id: str = "") -> str:
    if explicit_page_id:
        return explicit_page_id
    state = read_apply_state(agent) or {}
    page_id = str(state.get("page_id") or "")
    if not page_id:
        raise RuntimeError("No page_id supplied and no active apply state found")
    return page_id


def cmd_fill_text(args):
    from services.playwright_utf8 import fill_text_verified, read_value_file

    agent = args.agent or os.environ.get("APPLY_AGENT", "solo")
    page_id = _active_page_id(agent, args.page_id or "")
    value = read_value_file(args.value_file) if args.value_file else args.value
    check = fill_text_verified(
        agent=agent,
        session=args.session,
        target=args.target,
        value=value,
        page_id=page_id,
        label=args.label or args.target,
    )
    print(json.dumps(check, ensure_ascii=False))


def cmd_utf8_finalize(args):
    from services.utf8_integrity import finalize_report

    agent = args.agent or os.environ.get("APPLY_AGENT", "solo")
    page_id = _active_page_id(agent, args.page_id or "")
    path = finalize_report(agent=agent, page_id=page_id)
    print(f"UTF-8 VERIFIED: {path}")


def cmd_utf8_audit(args):
    from services.utf8_integrity import audit_utf8_file

    agent = args.agent or os.environ.get("APPLY_AGENT", "solo")
    sandbox = Path(get_playwright_sandbox(agent))
    if not sandbox.exists():
        print(f"Sandbox missing: {sandbox}", file=sys.stderr)
        sys.exit(2)
    failures = []
    for path in sorted(sandbox.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() in {".txt", ".md", ".json", ".js", ".sh"}:
            reasons = audit_utf8_file(path)
        elif path.suffix.lower() == ".pdf" and path.name.lower().startswith("ldm_"):
            reasons = [] if b"/ToUnicode" in path.read_bytes() else ["pdf-missing-unicode-map"]
        else:
            continue
        if reasons:
            failures.append({"path": str(path), "reasons": reasons})
    if failures:
        print(json.dumps(failures, ensure_ascii=False, indent=2), file=sys.stderr)
        sys.exit(1)
    print(f"UTF-8 artifact audit passed: {sandbox}")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    sys.stderr.reconfigure(encoding="utf-8", errors="strict")

    parser = argparse.ArgumentParser(description="Helpers candidature pipeline")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # ldm
    p_ldm = sub.add_parser("ldm", help="Générer LDM et sauvegarder texte")
    p_ldm.add_argument("entreprise")
    p_ldm.add_argument("poste")
    p_ldm.add_argument("--ville", default="")
    p_ldm.add_argument("--page-id", default="", help="Notion page ID for description fetch/cache")
    p_ldm.add_argument("--agent", default="", help="Agent sandbox name: codex, claude, or solo")
    p_ldm.add_argument("--copy", action="store_true", help="Copier fichiers dans sandbox")
    p_ldm.set_defaults(func=cmd_ldm)

    # ldm-json
    p_lj = sub.add_parser("ldm-json", help="Print LDM text as JSON string")
    p_lj.add_argument("--agent", default="", help="Agent sandbox name: codex, claude, or solo")
    p_lj.set_defaults(func=cmd_ldm_json)

    # otp
    p_otp = sub.add_parser("otp", help="Récupérer dernier OTP depuis Gmail")
    p_otp.add_argument("patterns", nargs="*", help="Sous-chaînes à chercher dans From:")
    p_otp.set_defaults(func=cmd_otp)

    # url
    p_url = sub.add_parser("url", help="Récupérer URL Notion d'une offre")
    p_url.add_argument("page_id")
    p_url.set_defaults(func=cmd_url)

    # status
    p_st = sub.add_parser("status", help="Mettre à jour statut Notion")
    p_st.add_argument("page_id")
    p_st.add_argument("status")
    p_st.add_argument("--agent", default="", help="Agent name for local lock release")
    p_st.set_defaults(func=cmd_status)

    # copy
    p_cp = sub.add_parser("copy", help="Copier CV/LDM/Plaquette dans sandbox")
    p_cp.add_argument("entreprise")
    p_cp.add_argument("--agent", default="", help="Agent sandbox name: codex, claude, or solo")
    p_cp.set_defaults(func=cmd_copy)

    # state-write
    p_sw = sub.add_parser("state-write", help="Écrire l'état de session pour le handoff")
    p_sw.add_argument("--agent", default="", help="Agent: codex, claude, solo")
    p_sw.add_argument("--page-id", default="")
    p_sw.add_argument("--entreprise", default="")
    p_sw.add_argument("--poste", default="")
    p_sw.add_argument("--url", default="")
    p_sw.add_argument("--ats-type", default="")
    p_sw.add_argument("--step", default="claimed", choices=list(_VALID_STEPS))
    p_sw.add_argument("--submit-ready", action="store_true")
    p_sw.set_defaults(func=cmd_state_write)

    # state-read
    p_sr = sub.add_parser("state-read", help="Lire l'état de session (handoff)")
    p_sr.add_argument("--agent", default="", help="Agent: codex, claude, solo")
    p_sr.set_defaults(func=cmd_state_read)

    # fill-text: native playwright-cli fill followed by exact DOM readback
    p_fill = sub.add_parser("fill-text", help="Remplir un champ et vérifier UTF-8 dans le DOM")
    p_fill.add_argument("--agent", default="", help="Agent: codex, claude, solo")
    p_fill.add_argument("--session", required=True, help="Session playwright-cli")
    p_fill.add_argument("--target", required=True, help="Ref ou locator playwright-cli")
    source = p_fill.add_mutually_exclusive_group(required=True)
    source.add_argument("--value", help="Valeur texte (argument Unicode direct, jamais via pipe)")
    source.add_argument("--value-file", help="Fichier source lu strictement en UTF-8")
    p_fill.add_argument("--page-id", default="")
    p_fill.add_argument("--label", default="")
    p_fill.set_defaults(func=cmd_fill_text)

    # utf8-finalize: mandatory evidence consumed by pre_submit_gate.py
    p_final = sub.add_parser("utf8-finalize", help="Finaliser les contrôles texte UTF-8")
    p_final.add_argument("--agent", default="", help="Agent: codex, claude, solo")
    p_final.add_argument("--page-id", default="")
    p_final.set_defaults(func=cmd_utf8_finalize)

    # utf8-audit: strict audit of text artifacts copied/generated for Playwright
    p_audit = sub.add_parser("utf8-audit", help="Auditer les artefacts texte du sandbox")
    p_audit.add_argument("--agent", default="", help="Agent: codex, claude, solo")
    p_audit.set_defaults(func=cmd_utf8_audit)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
