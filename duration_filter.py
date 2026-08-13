"""
Classe chaque offre 'À postuler' par DURÉE de contrat lue sur la page :
  - twelve     : durée = 12 mois (ou 1 an) exactement
  - not_twelve : durée clairement ≠ 12 mois (6/18/24/36 mois, 2/3 ans, stage…)
  - unknown    : aucune durée détectée OU fourchette (ex. 12 à 24 mois) -> à demander

Ne modifie PAS Notion. Écrit le verdict dans .duration.json pour revue.
"""
import json
import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
K = os.environ["NOTION_API_KEY"]; DB = os.environ["NOTION_DATABASE_ID"]
H = {"Authorization": f"Bearer {K}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"}


def fetch_apostuler():
    out, cur = [], None
    while True:
        b = {"filter": {"property": "Statut", "select": {"equals": "À postuler"}}, "page_size": 100}
        if cur: b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query", headers=H, json=b, timeout=20).json()
        for p in r["results"]:
            pr = p["properties"]
            ent = "".join(t["plain_text"] for t in pr["Entreprise"]["title"])
            poste = "".join(t["plain_text"] for t in pr.get("Poste", {}).get("rich_text", []))
            link = pr.get("Link", {}).get("url") or ""
            out.append({"id": p["id"], "ent": ent, "poste": poste, "link": link})
        if not r.get("has_more"): break
        cur = r["next_cursor"]
    return out


MOIS_RE = re.compile(r"(\d{1,2})\s*mois", re.I)
AN_RE = re.compile(r"(\d{1,2})\s*an(?:s|né)", re.I)
RANGE_RE = re.compile(r"(\d{1,2})\s*(?:à|-|/|et)\s*(\d{1,2})\s*(?:mois|ans)", re.I)


def classify_text(txt):
    """Renvoie (verdict, preuve)."""
    low = txt.lower()
    # fourchette d'abord
    rng = RANGE_RE.search(low)
    if rng:
        a, b = int(rng.group(1)), int(rng.group(2))
        if a == b == 12:
            return "twelve", rng.group(0)
        return "unknown", "fourchette " + rng.group(0)
    months = set()
    for m in MOIS_RE.finditer(low):
        v = int(m.group(1))
        if 1 <= v <= 48: months.add(v)
    for m in AN_RE.finditer(low):
        v = int(m.group(1))
        if 1 <= v <= 4: months.add(v * 12)
    # durées de contrat plausibles uniquement (>=6 mois) pour éviter le bruit
    contract = {m for m in months if m in (6, 8, 10, 12, 13, 18, 24, 36)}
    if not contract:
        return "unknown", ""
    if contract == {12}:
        return "twelve", "12 mois"
    if 12 in contract and len(contract) > 1:
        return "unknown", "plusieurs durées " + str(sorted(contract))
    return "not_twelve", str(sorted(contract))


def main():
    offers = fetch_apostuler()
    print(f"{len(offers)} offres À postuler à classer", flush=True)
    res = []
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://localhost:9222")
        ctx = b.contexts[0]
        pg = ctx.new_page(); pg.set_viewport_size({"width": 1280, "height": 900})
        for i, o in enumerate(offers, 1):
            verdict, proof = "unknown", "no_link"
            if o["link"]:
                try:
                    pg.goto(o["link"], wait_until="domcontentloaded", timeout=35000)
                    pg.wait_for_timeout(1800)
                    txt = pg.inner_text("body")
                    verdict, proof = classify_text(txt)
                except Exception as e:
                    verdict, proof = "unknown", f"load_err"
            o2 = {**o, "verdict": verdict, "proof": proof}
            res.append(o2)
            print(f"{i:2}/{len(offers)} [{verdict:10}] {o['ent'][:24]:24} | {proof[:24]}", flush=True)
            time.sleep(0.4)
        pg.close()
    json.dump(res, open(ROOT / ".duration.json", "w"), ensure_ascii=False, indent=1)
    from collections import Counter
    c = Counter(x["verdict"] for x in res)
    print("==== " + ", ".join(f"{k}={v}" for k, v in c.items()) + " ====", flush=True)


if __name__ == "__main__":
    main()
