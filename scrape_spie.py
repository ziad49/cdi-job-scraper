"""
Scraper SPIE (site spie-job.com, ATS Talentsoft = SPA JavaScript).

Le site charge ses offres en JavaScript → on passe par le navigateur CDP
(Chrome for Testing sur :9222, comme scrape_jobteaser.py), on recherche les
mots-clés QHSE/EHS, on filtre les alternances pertinentes et on insère dans
Notion en 'À postuler'.

Prérequis : Chrome for Testing lancé sur le port 9222.
Usage : .venv/bin/python scrape_spie.py
"""
import os, re, time, unicodedata
import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

load_dotenv(".env")
H = {"Authorization": f"Bearer {os.environ['NOTION_API_KEY']}",
     "Notion-Version": "2022-06-28", "Content-Type": "application/json"}
DB = os.environ["NOTION_DATABASE_ID"]

QUERIES = ["QHSE", "HSE", "EHS", "QSE", "QHSSE", "prévention", "sécurité environnement"]
QHSE_KW = ["qhse", "hse", "ehs", "qse", "sse", "sécurit", "securit", "prévent",
           "prevent", "qualité", "qualite", "environnement", "risques", "préventeur"]
ALT_KW = ["alternance", "alternant", "apprenti", "apprentissage"]


def norm(s):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", (s or "").lower())
                  .encode("ascii", "ignore").decode())


def notion_present():
    present, cur = set(), None
    while True:
        b = {"page_size": 100}
        if cur:
            b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query", headers=H, json=b, timeout=30).json()
        for p in r["results"]:
            ent = "".join(t["plain_text"] for t in p["properties"].get("Entreprise", {}).get("title", []))
            po = "".join(t["plain_text"] for t in p["properties"].get("Poste", {}).get("rich_text", []))
            present.add((norm(ent), norm(po)[:14]))
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    return present


def insert(titre, ville, link):
    props = {
        "Entreprise": {"title": [{"text": {"content": "SPIE"}}]},
        "Poste": {"rich_text": [{"text": {"content": titre[:200]}}]},
        "Statut": {"select": {"name": "À postuler"}},
        "Type de contrat": {"select": {"name": "Alternance"}},
        "Link": {"url": link},
        "Notes": {"rich_text": [{"text": {"content": "🔗 Scrapée sur spie-job.com (Talentsoft)"}}]},
    }
    if ville:
        props["Ville"] = {"rich_text": [{"text": {"content": ville[:100]}}]}
    r = requests.post("https://api.notion.com/v1/pages", headers=H,
                      json={"parent": {"database_id": DB}, "properties": props}, timeout=30)
    return r.status_code == 200


def main():
    present = notion_present()
    found = {}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://localhost:9222")
        ctx = b.contexts[0]
        pg = ctx.new_page()
        for q in QUERIES:
            try:
                # recherche interactive : taper le mot-clé dans le champ puis Entrée
                pg.goto("https://www.spie-job.com/", wait_until="domcontentloaded", timeout=45000)
                pg.wait_for_timeout(4000)
                box = pg.locator("input").first
                box.click(); box.fill(q); pg.wait_for_timeout(400)
                pg.keyboard.press("Enter"); pg.wait_for_timeout(6500)
                for _ in range(4):
                    pg.mouse.wheel(0, 1200); pg.wait_for_timeout(1200)
                cards = pg.locator("a[href*='/offer/']")
                for i in range(cards.count()):
                    try:
                        href = (cards.nth(i).get_attribute("href") or "").split("?")[0]
                        if not href.startswith("http"):
                            href = "https://www.spie-job.com" + href
                        lines = [l.strip() for l in cards.nth(i).inner_text().split("\n") if l.strip()]
                        if not lines:
                            continue
                        titre = lines[0]
                        ville = lines[-1] if len(lines) > 1 else ""
                        found[href] = (titre, ville)
                    except Exception:
                        pass
            except Exception as e:
                print(f"  ERR requête '{q}': {str(e)[:40]}", flush=True)
            time.sleep(0.5)
        pg.close()

    # filtrer QHSE + alternance, dédup, insérer
    added = skipped = 0
    for href, (titre, ville) in found.items():
        low = titre.lower()
        if not any(k in low for k in QHSE_KW):
            continue
        # l'alternance n'est pas toujours dans le titre -> on garde si QHSE (le contrat sera vérifié)
        k = (norm("SPIE"), norm(titre)[:14])
        if k in present:
            skipped += 1; continue
        if insert(titre, ville, href):
            added += 1; present.add(k)
            print(f"  AJOUTÉE : {titre[:50]} | {ville[:20]}", flush=True)
    print(f"== SPIE : {added} ajoutées | {skipped} déjà présentes | {len(found)} offres vues ==", flush=True)


if __name__ == "__main__":
    main()
