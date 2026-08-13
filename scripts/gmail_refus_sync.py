"""Gmail refus sync — lit Gmail via Playwright et update Notion Refusés DB.

NOTION 4-PAGES RULE (voir memory feedback_notion_4_pages) :
  - Quand un refus est confirmé matché : MOVE l'entry de DB Postulé → DB Refusés
    (1 page = 1 libellé : on garde pas le statut "Refusée" dans la page Postulé).
  - Quand pas de match : ajoute une entry orpheline dans DB Refusés (statut "Refusée").

State persistant (.tmp/refus_last_sync.json) :
  - last_synced_at : date du dernier sync (init = 2026-05-13)
  - last_refus_signatures : 2 dernières signatures ajoutées (overlap idempotence)

Workflow :
  1. Charger state → calc gmail_after_date = last_synced - 2 jours (overlap sécurité)
  2. Ouvrir Gmail, query `after:YYYY/MM/DD (refus keywords)`
  3. Pour chaque mail-refus :
       a. Filtrer faux positifs
       b. Match contre DB Postulé par nom entreprise
       c. Skip si signature ∈ last_refus_signatures OU déjà dans Refusés DB
       d. Sinon : COPY into Refusés DB (statut Refusée) + ARCHIVE l'original dans Postulé
  4. Sauver state : last_synced_at = aujourd'hui, last_refus_signatures = 2 derniers ajoutés

Usage:
  py scripts/gmail_refus_sync.py              # sync incrémental (depuis last_synced - 2j)
  py scripts/gmail_refus_sync.py --since 2026-05-13   # override date de départ
  py scripts/gmail_refus_sync.py --dry-run    # voir sans écrire
"""
from __future__ import annotations
import os
import sys
import json
import re
import subprocess
import argparse
from datetime import datetime, timedelta, date

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests
from dotenv import load_dotenv
load_dotenv()

PW = r"playwright-cli"
_AGENT = (os.environ.get("APPLY_AGENT") or "claude").strip().lower() or "claude"
SESSION = f"{_AGENT}-wttj"

NOTION_API = "https://api.notion.com/v1"
H = {
    "Authorization": f"Bearer {os.environ['NOTION_API_KEY']}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}
ARCHIVE_DB = os.environ["NOTION_DATABASE_ID"]
REFUS_DB = os.environ.get("NOTION_REFUS_DB_ID")
if not REFUS_DB:
    print("[ERR] NOTION_REFUS_DB_ID not set in .env"); sys.exit(1)

# Refus regex (in subject or body)
REFUS_KEYWORDS = [
    r"n'est pas retenue",
    r"non retenu[e]?",
    r"n[ée] retenu[e]?",
    r"n['']avons pas (?:pu )?donner suite",
    r"ne pourrons pas donner suite",
    r"nous regrettons",
    r"votre profil[, ]+bien qu'int[ée]ressant",
    r"votre candidature.*pas retenue",
    r"d[ée]cline votre candidature",
    r"sans suite",
    r"après étude attentive",
    r"vous remerci(?:ons|e) pour.*candidature.*malheureusement",
]
REFUS_RE = re.compile("|".join(REFUS_KEYWORDS), re.IGNORECASE)

# Templates anti-faux-positifs (emails de confirmation contiennent souvent "Sans nouvelle de notre part dans X semaines, considérez non retenue")
FALSE_POSITIVE = [
    r"merci.*candidature",
    r"confirmation de.*candidature",
    r"votre candidature.*a.*bien.*re[çc]u",
    r"nous avons bien (re[çc]u|enregistr[ée]).*candidature",
    r"accus[ée] de r[ée]ception",
]
FALSE_POSITIVE_RE = re.compile("|".join(FALSE_POSITIVE), re.IGNORECASE)


def run_pw(js: str, timeout: int = 90) -> dict | list:
    proc = subprocess.run(
        [PW, "--raw", f"-s={SESSION}", "run-code", js],
        capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace"
    )
    out = (proc.stdout or "").strip()
    if out.startswith("{") and out.endswith("}"):
        try: return json.loads(out)
        except: pass
    if out.startswith("[") and out.endswith("]"):
        try: return json.loads(out)
        except: pass
    return {"err": "parse", "raw": out[:300]}


def fetch_gmail_refus_emails(after_date: str | None = None, days: int | None = None) -> list[dict]:
    """Open Gmail, search refus keywords, return list of email metadata.

    Args:
        after_date : 'YYYY/MM/DD' Gmail format. Si fourni, utilise `after:DATE`.
        days       : fallback ; utilise `newer_than:Nd` si after_date est None.
    """
    query_terms = [
        '"n\'est pas retenue"',
        '"non retenue"',
        '"nous regrettons"',
        '"n\'avons pas pu donner suite"',
        '"ne pourrons pas donner suite"',
        '"votre profil, bien qu"',
    ]
    date_filter = f" after:{after_date}" if after_date else f" newer_than:{days or 30}d"
    query = "(" + " OR ".join(query_terms) + ")" + date_filter
    encoded = query.replace('"', '%22').replace(' ', '+').replace("'", '%27')

    js = (
        'async page => { '
        f'await page.goto("https://mail.google.com/mail/u/0/#search/{encoded}", {{waitUntil:"domcontentloaded", timeout:30000}}); '
        'await page.waitForTimeout(6000); '
        # Loop through pages of results
        'const allRows = []; '
        'for (let p = 0; p < 3; p++) { '
        '  await page.waitForTimeout(2000); '
        '  const rows = await page.evaluate(() => { '
        '    const trs = Array.from(document.querySelectorAll("tr.zA")); '
        '    return trs.map(t => { '
        '      const fromEl = t.querySelector(".yX, .zF, .yW"); '
        '      const subjEl = t.querySelector(".bog, .y6, .a4W"); '
        '      const dateEl = t.querySelector(".xW, .xY"); '
        '      const id = t.getAttribute("id") || ""; '
        '      return { '
        '        from: (fromEl ? fromEl.innerText : "").slice(0, 80), '
        '        subject: (subjEl ? subjEl.innerText : "").slice(0, 200), '
        '        snippet: t.innerText.slice(0, 300).replace(/\\s+/g, " "), '
        '        date: (dateEl ? dateEl.innerText : "").slice(0, 30), '
        '        id: id '
        '      }; '
        '    }); '
        '  }); '
        '  for (const r of rows) { if (!allRows.find(x => x.snippet === r.snippet)) allRows.push(r); } '
        '  const nextBtn = await page.evaluate(() => { const b = Array.from(document.querySelectorAll("[role=button]")).find(x => /Plus ancien|Older/i.test(x.getAttribute("aria-label") || "")); if (b && !b.getAttribute("aria-disabled")) { b.click(); return true; } return false; }); '
        '  if (!nextBtn) break; '
        '  await page.waitForTimeout(3500); '
        '} '
        'return allRows; '
        '}'
    )
    return run_pw(js, timeout=120)


def normalize_company(name: str) -> str:
    name = name.lower().strip()
    # Remove suffixes
    for suf in [' sa', ' sas', ' france', ' group', ' groupe', ' h/f', ' f/h', ' international']:
        name = name.replace(suf, '')
    # Remove punctuation
    name = re.sub(r'[^a-z0-9 ]', ' ', name)
    name = re.sub(r'\s+', ' ', name).strip()
    return name


def fetch_postulee_pages() -> list[dict]:
    """Toutes les pages de DB Postulé (1 page = 1 libellé : tout est "Postulée")."""
    pages, cursor = [], None
    while True:
        body = {"page_size": 100}
        if cursor: body["start_cursor"] = cursor
        r = requests.post(f"{NOTION_API}/databases/{ARCHIVE_DB}/query", headers=H, json=body, timeout=30).json()
        pages.extend(r.get("results", []))
        if not r.get("has_more"): break
        cursor = r.get("next_cursor")
    return pages


def fetch_existing_refus_signatures() -> set:
    """Signatures des refus déjà présents dans DB Refusés (anti-doublon)."""
    from services.refus_state import make_signature
    sigs = set()
    cursor = None
    while True:
        body = {"page_size": 100}
        if cursor: body["start_cursor"] = cursor
        r = requests.post(f"{NOTION_API}/databases/{REFUS_DB}/query", headers=H, json=body, timeout=30).json()
        for p in r.get("results", []):
            ent_title = p["properties"].get("Entreprise", {}).get("title", [])
            ent = ent_title[0]["plain_text"] if ent_title else ""
            poste = "".join(t.get("plain_text", "") for t in (p["properties"].get("Poste", {}).get("rich_text") or []))
            if ent:
                sigs.add(make_signature(ent, poste))
        if not r.get("has_more"): break
        cursor = r.get("next_cursor")
    return sigs


# Schema cache : props existant dans chaque DB (pour copy filtrée)
_SCHEMA_CACHE: dict[str, set] = {}
def _target_props(db_id: str) -> set:
    if db_id not in _SCHEMA_CACHE:
        s = requests.get(f"{NOTION_API}/databases/{db_id}", headers=H, timeout=15).json()
        _SCHEMA_CACHE[db_id] = set(s.get("properties", {}).keys())
    return _SCHEMA_CACHE[db_id]


def match_archive(email: dict, archives: list[dict]) -> dict | None:
    """Try to match a refus email to an Archive entry."""
    from_low = email["from"].lower()
    subj_low = email["subject"].lower()
    snip_low = email["snippet"].lower()

    for p in archives:
        ent = p["properties"]["Entreprise"]["title"][0]["plain_text"] if p["properties"]["Entreprise"]["title"] else ""
        poste = "".join(t.get("plain_text","") for t in (p["properties"].get("Poste",{}).get("rich_text") or []))
        if not ent: continue
        ent_norm = normalize_company(ent)
        if len(ent_norm) < 3: continue
        # Match company name in from / subject / snippet
        if ent_norm in from_low or ent_norm in subj_low or ent_norm in snip_low:
            return p
        # Also try first 2 words
        first_words = ' '.join(ent_norm.split()[:2])
        if len(first_words) > 4 and (first_words in from_low or first_words in subj_low or first_words in snip_low):
            return p
    return None


def _copy_properties(src_page: dict, dst_db: str, override_status: str = "Refusée") -> dict:
    """Build properties payload copying only props that exist in dst_db schema."""
    target = _target_props(dst_db)
    src_props = src_page.get("properties", {})
    out: dict = {}
    for name, val in src_props.items():
        if name not in target: continue
        t = val.get("type")
        if t == "title":
            out[name] = {"title": val.get("title", [])}
        elif t == "rich_text":
            out[name] = {"rich_text": val.get("rich_text", [])}
        elif t == "url":
            out[name] = {"url": val.get("url")}
        elif t == "select":
            s = val.get("select")
            if s: out[name] = {"select": {"name": s["name"]}}
        elif t == "multi_select":
            out[name] = {"multi_select": [{"name": o["name"]} for o in val.get("multi_select", [])]}
        elif t == "date":
            d = val.get("date")
            if d: out[name] = {"date": d}
        elif t == "checkbox":
            out[name] = {"checkbox": val.get("checkbox", False)}
        elif t == "number":
            out[name] = {"number": val.get("number")}
    # Force Statut = Refusée
    if "Statut" in target:
        out["Statut"] = {"select": {"name": override_status}}
    return out


def move_postulee_to_refuses(matched: dict, email: dict, dry_run: bool = False) -> str | None:
    """COPY matched page from Postulé DB → Refusés DB + ARCHIVE original.
    Adds the email refus context (subject/from/snippet/date) if Refusés DB has those fields.
    """
    props = _copy_properties(matched, REFUS_DB, override_status="Refusée")
    target = _target_props(REFUS_DB)
    # Add refus context if columns exist
    if "Date refus" in target:
        props["Date refus"] = {"date": {"start": date.today().isoformat()}}
    if "Source email" in target:
        props["Source email"] = {"rich_text": [{"text": {"content": email["from"][:200]}}]}
    if "Objet email" in target:
        props["Objet email"] = {"rich_text": [{"text": {"content": email["subject"][:200]}}]}
    if "Extrait email" in target:
        props["Extrait email"] = {"rich_text": [{"text": {"content": email["snippet"][:1000]}}]}
    if "Notes" in target:
        props["Notes"] = {"rich_text": [{"text": {"content": f"Move depuis Postulé page_id={matched['id']} | Sync {datetime.now().isoformat()[:16]}"[:500]}}]}

    if dry_run:
        return "dry-run-id"
    r = requests.post(f"{NOTION_API}/pages", headers=H, json={"parent": {"database_id": REFUS_DB}, "properties": props}, timeout=20)
    if not r.ok:
        print(f"    ! Copy fail: {r.text[:200]}")
        return None
    new_id = r.json().get("id")
    # Archive original in Postulé
    requests.patch(f"{NOTION_API}/pages/{matched['id']}", headers=H, json={"archived": True}, timeout=15)
    return new_id


def insert_orphan_refus(email: dict, dry_run: bool = False) -> str | None:
    """Create a new entry in Refusés DB for an unmatched refus email (statut Refusée)."""
    target = _target_props(REFUS_DB)
    # Extract entreprise from email From
    m = re.match(r'^([^<\d]+?)\s*(?:<|noreply|recrutement|hr|rh)', email["from"], re.IGNORECASE)
    ent = (m.group(1) if m else email["from"])[:80]

    props: dict = {}
    if "Entreprise" in target:
        props["Entreprise"] = {"title": [{"text": {"content": ent[:100]}}]}
    if "Poste" in target:
        props["Poste"] = {"rich_text": [{"text": {"content": ""}}]}
    if "Statut" in target:
        props["Statut"] = {"select": {"name": "Refusée"}}
    if "Date refus" in target:
        props["Date refus"] = {"date": {"start": date.today().isoformat()}}
    if "Source email" in target:
        props["Source email"] = {"rich_text": [{"text": {"content": email["from"][:200]}}]}
    if "Objet email" in target:
        props["Objet email"] = {"rich_text": [{"text": {"content": email["subject"][:200]}}]}
    if "Extrait email" in target:
        props["Extrait email"] = {"rich_text": [{"text": {"content": email["snippet"][:1000]}}]}
    if "Notes" in target:
        props["Notes"] = {"rich_text": [{"text": {"content": f"Orphelin (pas de match dans Postulé) | Sync {datetime.now().isoformat()[:16]}"[:500]}}]}

    if dry_run:
        return "dry-run-id"
    r = requests.post(f"{NOTION_API}/pages", headers=H, json={"parent": {"database_id": REFUS_DB}, "properties": props}, timeout=20)
    return r.json().get("id") if r.ok else None


def main():
    from services.refus_state import (
        load_state, save_state, gmail_after_date, make_signature, today_iso,
    )

    parser = argparse.ArgumentParser()
    parser.add_argument("--since", help="Override start date YYYY-MM-DD (default = state last_synced - 2 jours)")
    parser.add_argument("--dry-run", action="store_true", help="Show what would happen, don't write to Notion")
    args = parser.parse_args()

    state = load_state()
    if args.since:
        after = args.since.replace("-", "/")
        print(f"[REFUS SYNC] Override --since {args.since} → Gmail filter after:{after}")
    else:
        after = gmail_after_date(state)
        print(f"[REFUS SYNC] State last_synced={state['last_synced_at']} → Gmail filter after:{after}")
        if state.get("last_refus_signatures"):
            print(f"  overlap signatures (skip si déjà ajoutés) : {state['last_refus_signatures']}")

    emails = fetch_gmail_refus_emails(after_date=after)
    if not isinstance(emails, list):
        print(f"[ERR] Failed to fetch emails: {emails}")
        sys.exit(1)
    print(f"  → {len(emails)} email candidates trouvés")

    # Filter true refus (avoid false positives)
    real_refus = []
    for e in emails:
        text = f"{e['subject']} {e['snippet']}".lower()
        if not REFUS_RE.search(text):
            continue
        if FALSE_POSITIVE_RE.search(text) and "n'est pas retenue" not in text and "regrettons" not in text and "ne pourrons pas donner suite" not in text:
            continue
        real_refus.append(e)
    print(f"  → {len(real_refus)} vrais refus après filtrage")

    if not real_refus:
        print("[OK] Aucun refus à traiter")
        if not args.dry_run:
            save_state(last_synced_at=today_iso(), last_refus_signatures=state.get("last_refus_signatures", []))
        return

    print("[FETCH] Chargement DB Postulé + signatures Refusés existantes...")
    postulee = fetch_postulee_pages()
    print(f"  → {len(postulee)} pages dans Postulé")
    existing_sigs = fetch_existing_refus_signatures()
    print(f"  → {len(existing_sigs)} signatures déjà dans Refusés")

    overlap_sigs = set(state.get("last_refus_signatures", []))
    stats = {"matched_moved": 0, "orphan_added": 0, "skipped_doublon": 0, "errors": 0}
    new_signatures: list[str] = []

    for e in real_refus:
        matched = match_archive(e, postulee)
        if matched:
            ent = matched["properties"]["Entreprise"]["title"][0]["plain_text"] if matched["properties"]["Entreprise"]["title"] else ""
            poste = "".join(t.get("plain_text", "") for t in (matched["properties"].get("Poste", {}).get("rich_text") or []))
            sig = make_signature(ent, poste)
        else:
            m = re.match(r'^([^<\d]+?)\s*(?:<|noreply|recrutement|hr|rh)', e["from"], re.IGNORECASE)
            ent = (m.group(1) if m else e["from"])[:80]
            sig = make_signature(ent, e["subject"][:60])

        if sig in overlap_sigs or sig in existing_sigs:
            stats["skipped_doublon"] += 1
            continue

        action = "MOVE Postulé→Refusés" if matched else "ADD orphan Refusés"
        print(f"\n  [{action}] from={e['from'][:30]:<30} sig={sig[:60]}")
        if args.dry_run:
            new_signatures.append(sig)
            continue
        try:
            if matched:
                new_id = move_postulee_to_refuses(matched, e)
                if new_id:
                    stats["matched_moved"] += 1
                    new_signatures.append(sig)
                else:
                    stats["errors"] += 1
            else:
                new_id = insert_orphan_refus(e)
                if new_id:
                    stats["orphan_added"] += 1
                    new_signatures.append(sig)
                else:
                    stats["errors"] += 1
        except Exception as ex:
            print(f"    ❌ {ex}")
            stats["errors"] += 1

    print(f"\n[BILAN] {stats}")
    if not args.dry_run:
        save_state(last_synced_at=today_iso(), last_refus_signatures=new_signatures)
        print(f"[STATE] last_synced_at = {today_iso()} | overlap signatures = {new_signatures[-2:]}")


if __name__ == "__main__":
    main()
