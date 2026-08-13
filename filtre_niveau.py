"""
Filtre NIVEAU : ne garder que les offres Bac+5 / Master 2.

Ouvre chaque page d'offre 'À postuler', lit le niveau requis, et passe en
'Expirée' (réversible) toute offre clairement < Bac+5 (BTS, Bac+2/3, Bac+4 seul,
Licence, DUT/BUT...). Garde les Bac+5 / Master 2 / ingénieur / Bac+4-5 / non
précisé.

Résumable : les IDs déjà vérifiés sont stockés dans .niveau_checked.json ; en cas
de crash Chrome, relancer le script (il saute les offres déjà traitées).

Usage: .venv/bin/python filtre_niveau.py
"""
import os, re, json, requests
from pathlib import Path
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
H = {"Authorization": f"Bearer {os.environ['NOTION_API_KEY']}",
     "Notion-Version": "2022-06-28", "Content-Type": "application/json"}
DB = os.environ["NOTION_DATABASE_ID"]
CHECKED = ROOT / ".niveau_checked.json"

HIGH = re.compile(r"\b(master\s*2|m2\b|bac\s*\+?\s*5|ing[ée]nieur|bac\s*4\s*/\s*5|"
                  r"bac\s*\+?\s*4\s*(?:a|à|/)\s*5|bac\s*\+?\s*[2345]\s*(?:a|à)\s*bac\s*\+?\s*5)\b", re.I)
LOW = re.compile(r"\b(bts|dut|\bbut\b|\bcap\b|\bbep\b|licence|bachelor|"
                 r"bac\s*\+?\s*2|bac\s*\+?\s*3|bac\s*\+?\s*4(?!\s*(?:/|a|à)\s*5)|"
                 r"niveau\s*bac\s*\+?\s*[234])\b", re.I)


def fetch_apostuler():
    out, cur = [], None
    while True:
        b = {"filter": {"property": "Statut", "select": {"equals": "À postuler"}}, "page_size": 100}
        if cur:
            b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query", headers=H, json=b, timeout=30).json()
        for p in r["results"]:
            ent = "".join(t["plain_text"] for t in p["properties"].get("Entreprise", {}).get("title", []))
            link = p["properties"].get("Link", {}).get("url") or ""
            if link:
                out.append({"id": p["id"], "ent": ent, "link": link})
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    return out


def set_expiree(pid):
    requests.patch(f"https://api.notion.com/v1/pages/{pid}", headers=H,
                   json={"properties": {"Statut": {"select": {"name": "Expirée"}},
                         "Notes": {"rich_text": [{"text": {"content": "⬇️ Niveau < Bac+5 (vérifié sur la page)"}}]}}},
                   timeout=20)


def main():
    checked = set(json.load(open(CHECKED))) if CHECKED.exists() else set()
    offers = [o for o in fetch_apostuler() if o["id"] not in checked]
    print(f"À vérifier : {len(offers)} (déjà vérifiées : {len(checked)})", flush=True)
    removed = kept = 0
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://localhost:9222")
        ctx = b.contexts[0]
        pg = ctx.new_page()
        for i, o in enumerate(offers, 1):
            try:
                pg.goto(o["link"], wait_until="domcontentloaded", timeout=30000)
                pg.wait_for_timeout(1200)
                body = pg.inner_text("body")[:8000]
                has_high = bool(HIGH.search(body))
                has_low = bool(LOW.search(body))
                if has_low and not has_high:
                    set_expiree(o["id"]); removed += 1
                    verdict = "RETIRÉ"
                else:
                    kept += 1
                    verdict = "gardé"
                checked.add(o["id"])
                if i % 10 == 0:
                    json.dump(list(checked), open(CHECKED, "w"))
                    print(f"  [{i}/{len(offers)}] retirées={removed} gardées={kept}", flush=True)
            except Exception as e:
                print(f"  ERREUR {o['ent'][:20]}: {str(e)[:50]}", flush=True)
                json.dump(list(checked), open(CHECKED, "w"))
                if "closed" in str(e).lower() or "crash" in str(e).lower():
                    print("  >> Chrome fermé — relancer le script pour reprendre.", flush=True)
                    break
        pg.close()
    json.dump(list(checked), open(CHECKED, "w"))
    print(f"\n== Retirées (Expirée) : {removed} | Gardées : {kept} ==", flush=True)


if __name__ == "__main__":
    main()
