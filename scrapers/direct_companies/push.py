"""Push — insère les offres extraites dans Notion Pipeline.

Anti-doublon : matching fuzzy sur (entreprise, titre) contre l'Archive Postulée
ET le Pipeline. Si match → skip + log.

Tag spécial dans Notion : Notes = "[DIRECT-SCRAPE]" pour distinguer.
"""
from __future__ import annotations
import os
import re
import unicodedata
from typing import Optional

import requests
from dotenv import load_dotenv
load_dotenv()

import config
from utils.logger import get_logger
from .state import unpushed_offers, mark_offer_pushed, get_company, init_db

log = get_logger(__name__)

NOTION_API = "https://api.notion.com/v1"
H = {
    "Authorization": f"Bearer {config.NOTION_API_KEY}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def _fetch_existing_signatures() -> set[str]:
    """Récupère les signatures (entreprise + titre normalisés) de toutes les
    offres existantes (Pipeline + Archive). Évite les doublons cross-source.
    """
    sigs: set[str] = set()
    for db_id in (config.NOTION_PIPELINE_DB_ID, config.NOTION_DATABASE_ID):
        if not db_id: continue
        cursor = None
        while True:
            body = {"page_size": 100}
            if cursor: body["start_cursor"] = cursor
            r = requests.post(f"{NOTION_API}/databases/{db_id}/query",
                              headers=H, json=body, timeout=30)
            if r.status_code != 200:
                log.warning(f"Notion fetch err {r.status_code}: {r.text[:200]}")
                break
            payload = r.json()
            for p in payload.get("results", []):
                props = p.get("properties", {})
                title = (props.get("Entreprise") or {}).get("title") or []
                ent = title[0].get("plain_text", "") if title else ""
                rt = (props.get("Poste") or {}).get("rich_text") or []
                poste = "".join(t.get("plain_text", "") for t in rt)
                if ent and poste:
                    sigs.add(f"{_norm(ent)}|{_norm(poste)[:60]}")
            if not payload.get("has_more"): break
            cursor = payload.get("next_cursor")
    return sigs


def _direct_db_id() -> Optional[str]:
    """DB Notion dédiée (créée par setup_notion_db.py). Fallback : Pipeline."""
    db = (os.environ.get("NOTION_DIRECT_DB_ID") or "").strip()
    if db:
        return db
    log.warning("NOTION_DIRECT_DB_ID absent — fallback vers Pipeline. "
                "Lance `py -m scrapers.direct_companies.setup_notion_db` pour créer la DB dédiée.")
    return config.NOTION_PIPELINE_DB_ID or config.NOTION_DATABASE_ID


def _apply_method_select(raw: str) -> str:
    """Normalise apply_method en option du select Notion."""
    r = (raw or "").lower()
    if r.startswith("email"): return "email"
    if r.startswith("lien"): return "lien externe"
    if r == "form": return "form"
    return "inconnue"


def _create_notion_page(company_name: str, titre: str, ville: str, url: str,
                        description: str, apply_method: str, *,
                        domain: Optional[str] = None, naf: Optional[str] = None,
                        effectif: Optional[str] = None) -> Optional[str]:
    db = _direct_db_id()
    if not db:
        return None

    from datetime import date
    props = {
        "Entreprise": {"title": [{"text": {"content": company_name[:100]}}]},
        "Poste": {"rich_text": [{"text": {"content": titre[:200]}}]},
        "Ville": {"rich_text": [{"text": {"content": (ville or "")[:80]}}]},
        "Apply Method": {"select": {"name": _apply_method_select(apply_method)}},
        "Statut": {"select": {"name": "À postuler"}},
        "Date scrape": {"date": {"start": date.today().isoformat()}},
        "Notes": {"rich_text": [{"text": {"content": f"raw apply_method={apply_method}"[:1500]}}]},
    }
    if url:
        # Le DB dédié a un schéma avec champ "URL offre". Si on push vers la DB
        # Pipeline (fallback) ce sera la propriété "Link".
        if (os.environ.get("NOTION_DIRECT_DB_ID") or "").strip():
            props["URL offre"] = {"url": url}
        else:
            props["Link"] = {"url": url}
    if domain:
        props["Domain"] = {"url": f"https://{domain}" if not domain.startswith("http") else domain}
    if naf:
        props["NAF"] = {"rich_text": [{"text": {"content": naf[:30]}}]}
    if effectif:
        props["Effectif"] = {"rich_text": [{"text": {"content": effectif[:10]}}]}

    body = {"parent": {"database_id": db}, "properties": props}
    if description:
        body["children"] = [{
            "object": "block", "type": "heading_2",
            "heading_2": {"rich_text": [{"text": {"content": "Description de l'offre"}}]},
        }, {
            "object": "block", "type": "paragraph",
            "paragraph": {"rich_text": [{"text": {"content": description[:1900]}}]},
        }]
    r = requests.post(f"{NOTION_API}/pages", headers=H, json=body, timeout=15)
    if r.status_code != 200:
        log.warning(f"Notion create err: {r.status_code} {r.text[:300]}")
        return None
    return r.json().get("id")


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="push")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)

    init_db()
    offers = unpushed_offers()
    if not offers:
        log.info("aucune offre à push.")
        return 0

    log.info(f"Push de {len(offers)} offres ({'dry-run' if args.dry_run else 'live'})")
    sigs = _fetch_existing_signatures()
    log.info(f"  Signatures Notion existantes: {len(sigs)}")

    n_pushed = 0
    n_dup = 0
    n_err = 0
    for o in offers:
        co = get_company(o["company_key"])
        if not co:
            n_err += 1; continue
        sig = f"{_norm(co.name)}|{_norm(o['titre'])[:60]}"
        if sig in sigs:
            n_dup += 1
            log.info(f"  -DUP : {co.name} | {o['titre'][:50]}")
            mark_offer_pushed(o["id"], notion_page_id="duplicate")
            continue

        if args.dry_run:
            log.info(f"  + DRY : {co.name} | {o['titre'][:50]} | {o['url'][:80]}")
            continue

        page_id = _create_notion_page(co.name, o["titre"], o["ville"], o["url"],
                                      o["description"], o["apply_method"],
                                      domain=co.domain, naf=co.naf, effectif=co.effectif)
        if page_id:
            mark_offer_pushed(o["id"], notion_page_id=page_id)
            n_pushed += 1
            sigs.add(sig)
            log.info(f"  +PUSH: {co.name} | {o['titre'][:50]}")
        else:
            n_err += 1

    log.info(f"Done. pushed={n_pushed}, duplicates={n_dup}, errors={n_err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
