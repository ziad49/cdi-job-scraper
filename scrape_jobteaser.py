"""
Scraper JobTeaser via navigateur réel (CDP) — contourne le 403 anti-bot.

Récupère les alternances QHSE sur jobteaser.com, applique les filtres
(QHSE + 12 mois + Bac+4/5 + début sept-oct 2026), et insère les offres
retenues dans Notion en 'À postuler' taguées ⭐ PRIORITÉ (source JobTeaser).

Pré-requis : Chrome for Testing lancé avec --remote-debugging-port=9222.
Usage : .venv/bin/python scrape_jobteaser.py [--dry-run]
"""
import argparse
import os
import re
import time
import unicodedata

import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(ROOT, ".env"))
K = os.environ["NOTION_API_KEY"]; DB = os.environ["NOTION_DATABASE_ID"]
NH = {"Authorization": f"Bearer {K}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"}

QUERIES = ["QHSE", "HSE", "QSE", "sécurité environnement", "qualité sécurité environnement",
           "prévention des risques", "animateur sécurité", "chargé de prévention"]

QHSE_TITLE = ["qhse", "hse", "qse", "sse", "ehs", "hsse", "santé sécurité", "sante securite",
              "sécurité environnement", "securite environnement", "prévention des risques",
              "preventeur", "préventeur", "animateur sécurité", "chargé de prévention",
              "qualité", "qualite", "environnement", "rse", "amélioration continue",
              "gestion des risques", "conformité", "hygiène"]
OFF_DOMAIN = ["cyber", "informatique", "réseau", "data", "logiciel", "développeur", "developpeur",
              "marketing", "commercial", "vente", "communication", "ressources humaines", "rh ",
              "comptab", "finance", "relation client", "marque", "achat", "juridique", "paie"]

MONTHS = {"janvier":1,"février":2,"fevrier":2,"mars":3,"avril":4,"mai":5,"juin":6,"juillet":7,
          "août":8,"aout":8,"septembre":9,"octobre":10,"novembre":11,"décembre":12,"decembre":12}


def _norm(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def title_qhse(titre):
    t = _norm(titre)
    if any(k in t for k in [_norm(x) for x in OFF_DOMAIN]):
        # garder si un mot QHSE fort est aussi présent
        if not any(k in t for k in ["qhse", "hse", "qse", "hygiene", "securite environ", "prevention des risques"]):
            return False
    return any(_norm(x) in t for x in QHSE_TITLE)


def dur_has12(txt):
    low = txt.lower()
    m = re.search(r"(\d{1,2})\s*(?:à|-|/|et)\s*(\d{1,2})\s*mois", low)
    if m:
        return int(m.group(1)) <= 12 <= int(m.group(2))
    m2 = re.findall(r"(\d{1,2})\s*mois", low)
    if m2:
        return any(int(x) == 12 for x in m2)
    if "1 an" in low or "12 mois" in low:
        return True
    return None  # inconnu


def niveau_bac45(txt):
    low = _norm(txt).replace(" ", "")
    if any(k in low for k in ["bac+4","bac+5","master","mastere","ingenieur","m2","bac+3/5","bac+2/5"]):
        return True
    if any(k in low for k in ["bac+2","bac+3","bts","dut","licence"]):
        return False
    return None


def start_ok(txt):
    low = txt.lower(); best = None
    for m in re.finditer(r"(début|debut|prise de poste|à partir|a partir|rentrée|dès|à compter)[^.\n]{0,40}", low):
        dm = re.search(r"(janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)\s*(20\d{2})?", m.group(0))
        if dm:
            c = (int(dm.group(2)) if dm.group(2) else 2026, MONTHS[dm.group(1)])
            if best is None or c < best:
                best = c
    if best is None:
        return None
    return best[1] >= 9 and best <= (2026, 10)


def existing_urls():
    urls = set(); cur = None
    while True:
        b = {"page_size": 100}
        if cur: b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query", headers=NH, json=b, timeout=20).json()
        for p in r["results"]:
            u = p["properties"].get("Link", {}).get("url") or ""
            if u: urls.add(u.split("?")[0])
        if not r.get("has_more"): break
        cur = r["next_cursor"]
    return urls


def insert(ent, titre, ville, link, note):
    props = {
        "Entreprise": {"title": [{"text": {"content": ent[:200]}}]},
        "Poste": {"rich_text": [{"text": {"content": titre[:200]}}]},
        "Ville": {"rich_text": [{"text": {"content": ville[:100]}}]},
        "Statut": {"select": {"name": "À postuler"}},
        "Type de contrat": {"select": {"name": "Alternance"}},
        "Taille entreprise": {"select": {"name": "Inconnue"}},
        "Link": {"url": link},
        "Notes": {"rich_text": [{"text": {"content": note[:1900]}}]},
    }
    r = requests.post("https://api.notion.com/v1/pages", headers=NH,
                      json={"parent": {"database_id": DB}, "properties": props}, timeout=20)
    return r.status_code == 200


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); args = ap.parse_args()
    seen = existing_urls()
    print(f"{len(seen)} URLs déjà en base.", flush=True)
    cards = {}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://localhost:9222")
        ctx = b.contexts[0]
        pg = ctx.new_page(); pg.set_viewport_size({"width": 1280, "height": 950})
        from urllib.parse import urlencode
        for q in QUERIES:
            url = "https://www.jobteaser.com/fr/job-offers?" + urlencode({"contractType": "apprenticeship", "q": q})
            try:
                pg.goto(url, wait_until="domcontentloaded", timeout=30000); pg.wait_for_timeout(2200)
                for sel in ["button:has-text('Continue without')", "button:has-text('Tout accepter')", "#onetrust-accept-btn-handler"]:
                    loc = pg.locator(sel).first
                    if loc.count() and loc.is_visible(timeout=800):
                        loc.click(); pg.wait_for_timeout(600); break
                for _ in range(3):
                    pg.mouse.wheel(0, 5000); pg.wait_for_timeout(600)
                js = "()=>{const out=[];const seen=new Set();document.querySelectorAll('a[href*=\"/job-offers/\"]').forEach(a=>{if(seen.has(a.href))return;seen.add(a.href);let c=a;for(let i=0;i<4;i++){if(c.parentElement)c=c.parentElement;}const lines=(c.innerText||'').split('\\n').map(s=>s.trim()).filter(Boolean);out.push({href:a.href,lines:lines.slice(0,4)});});return out;}"
                for d in pg.evaluate(js):
                    href = d["href"].split("?")[0]
                    if href not in cards and len(d["lines"]) >= 3:
                        cards[href] = d["lines"]
            except Exception as e:
                print(f"  query '{q}' err: {str(e)[:40]}", flush=True)
            time.sleep(0.3)
        print(f"{len(cards)} cartes uniques JobTeaser récupérées.", flush=True)

        # filtre liste : QHSE + 12 mois + nouvelle
        candidates = []
        for href, lines in cards.items():
            ent, titre = lines[0], lines[1]
            duree = lines[2] if len(lines) > 2 else ""
            ville = lines[3] if len(lines) > 3 else ""
            if href in seen:
                continue
            if not title_qhse(titre):
                continue
            if dur_has12(duree) is not True:  # exige 12 mois confirmé dans la carte
                continue
            candidates.append((href, ent, titre, ville))
        print(f"{len(candidates)} candidates (QHSE + 12 mois) → vérif niveau/date sur la page.", flush=True)

        inserted = 0
        for href, ent, titre, ville in candidates:
            niv, sd = None, None
            try:
                pg.goto(href, wait_until="domcontentloaded", timeout=25000); pg.wait_for_timeout(1200)
                body = pg.inner_text("body")[:6000]
                niv = niveau_bac45(body); sd = start_ok(body)
            except Exception:
                pass
            # garder si Bac+4/5 (ou inconnu) ET début ok (ou inconnu)
            if niv is False or sd is False:
                continue
            note = f"⭐ PRIORITÉ 12m-Bac45 — source JobTeaser ({ent[:30]})"
            print(f"  ✅ {ent[:22]:22} | {titre[:38]} | niv={niv} start={sd}", flush=True)
            if not args.dry_run:
                if insert(ent, titre, ville, href, note):
                    inserted += 1
            time.sleep(0.2)
        pg.close()
    print(f"\n== JobTeaser : {inserted} offres insérées en prioritaires =="
          + (" (DRY-RUN)" if args.dry_run else ""), flush=True)


if __name__ == "__main__":
    main()
