"""Filtre les nouvelles offres (.new_offers.json) : 12 mois + Bac+4/5 +
début sept-oct 2026, hors finance, hors CFA/centre de formation.
Garde -> 'À postuler' ⭐ PRIORITÉ ; rejette -> 'Expirée'."""
import os, json, re
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
from playwright.sync_api import sync_playwright

K = os.environ["NOTION_API_KEY"]; H = {"Authorization": f"Bearer {K}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"}
import requests
new = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".new_offers.json")))

MONTHS = {"janvier":1,"février":2,"fevrier":2,"mars":3,"avril":4,"mai":5,"juin":6,"juillet":7,"août":8,"aout":8,"septembre":9,"octobre":10,"novembre":11,"décembre":12,"decembre":12}
RANGE = re.compile(r"(\d{1,2})\s*(?:à|-|/|et)\s*(\d{1,2})\s*(?:mois|ans)", re.I)
MOIS = re.compile(r"(\d{1,2})\s*mois", re.I); AN = re.compile(r"(\d{1,2})\s*an(?:s|né)", re.I)
FIN_KW = ["analyste risques financiers", "rcci", "conformité contrôle interne", "blanchiment",
          "sécurité financière", "contrôle interne", "risques opérationnels", "souscripteur",
          "gestion d'actifs", "investissement", "reporting financier"]
CFA_KW = ["cfa", "institut de formation", "centre de formation", "organisme de formation",
          "aurlom", "afpa", "iscod", "studi", "esicad", "ipac", "iscom", "formation regional",
          "formation régional", "ecole de", "école de"]


def dur(t):
    low = t.lower(); m = RANGE.search(low)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return "12ok" if a <= 12 <= b else "autre"
    mois = set(int(x) for x in MOIS.findall(low) if 1 <= int(x) <= 48) | set(int(x)*12 for x in AN.findall(low) if 1 <= int(x) <= 4)
    cm = {x for x in mois if x in (6, 8, 10, 12, 13, 18, 24, 36)}
    if not cm: return "inconnue"
    return "12ok" if 12 in cm else "autre"


def niv(t):
    low = t.lower().replace(" ", "")
    # Niveau Bac+5 confirmé par les critères propres à ce script historique.
    bac5 = any(k in low for k in ["bac+5", "bac5", "master2", "mastere2", "m2", "niveau7",
                                  "ingenieur", "ingénieur", "bac+4/5", "bac+3/5", "bac+2/5",
                                  "bac+3àbac+5", "bac+4àbac+5", "diplomedingenieur"])
    if bac5:
        return "bac5"
    # Bac+4 seul (Master 1) → exclu
    if any(k in low for k in ["bac+4", "master1", "m1"]):
        return "bac4only"
    if any(k in low for k in ["bac+2", "bac+3", "bts", "dut", "licence"]):
        return "baclow"
    return "inconnu"


def sd(t):
    low = t.lower(); best = None
    for m in re.finditer(r"(début|debut|prise de poste|à partir|a partir|rentrée|dès|à compter)[^.\n]{0,40}", low):
        dm = re.search(r"(janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)\s*(20\d{2})?", m.group(0))
        if dm:
            c = (int(dm.group(2)) if dm.group(2) else 2026, MONTHS[dm.group(1)])
            if best is None or c < best: best = c
    return best


res = []
with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://localhost:9222"); ctx = b.contexts[0]
    pg = ctx.new_page(); pg.set_viewport_size({"width": 1100, "height": 800})
    for o in new:
        d, n, s = "inconnue", "inconnu", None
        try:
            pg.goto(o["link"], wait_until="domcontentloaded", timeout=22000); pg.wait_for_timeout(900)
            txt = pg.inner_text("body")[:6000]; d = dur(txt); n = niv(txt); s = sd(txt)
        except Exception:
            pass
        blob = (o["ent"] + " " + o["poste"]).lower()
        fin = any(k in blob for k in FIN_KW)
        cfa = any(k in blob for k in CFA_KW)
        startcls = "inconnue" if s is None else ("ok" if (s[1] >= 9 and s <= (2026, 10)) else "horscible")
        match = (not fin) and (not cfa) and d in ("12ok", "inconnue") and n in ("bac5", "inconnu") and startcls in ("ok", "inconnue")
        res.append({**o, "dur": d, "niv": n, "fin": fin, "cfa": cfa, "match": match})
    pg.close()


def patch(pid, props):
    for _ in range(4):
        try:
            requests.patch(f"https://api.notion.com/v1/pages/{pid}", headers=H, json={"properties": props}, timeout=30)
            return
        except Exception:
            import time as _t; _t.sleep(2)


keep = [x for x in res if x["match"]]; drop = [x for x in res if not x["match"]]
for x in keep:
    patch(x["id"], {"Statut": {"select": {"name": "À postuler"}}, "Notes": {"rich_text": [{"text": {"content": "⭐ PRIORITÉ 12m-Bac5 (début sept-oct 2026)"}}]}})
for x in drop:
    patch(x["id"], {"Statut": {"select": {"name": "Expirée"}}})
print("GARDÉES:", len(keep))
for x in keep: print("  ✅", x["ent"][:24], "|", x["poste"][:34], "| dur", x["dur"], "niv", x["niv"])
print("ÉLIMINÉES:", len(drop))
for x in drop:
    why = "finance" if x["fin"] else ("CFA" if x["cfa"] else f"dur={x['dur']} niv={x['niv']}")
    print("  ✗", x["ent"][:22], "|", x["poste"][:26], "|", why)
