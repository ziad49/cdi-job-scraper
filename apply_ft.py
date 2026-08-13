"""
Candidature automatique France Travail via le partenaire SOFTY.

Pour chaque offre FT 'À postuler' : clique Postuler -> choisit SOFTY -> remplit
(CV + Prénom + Nom + Email) -> coche les CGU -> Envoyer. Marque 'Postulée' au succès.

- Saute (et note) les offres qui passent par un AUTRE partenaire (Aplitrak,
  MyTalentPlug...) ou sans SOFTY, et celles qui échouent (captcha, champ inconnu).
- Résumable : IDs traités dans .ft_checked.json ; relancer après un crash Chrome.

Auto-submit autorisé par l'utilisateur. Usage : .venv/bin/python apply_ft.py
"""
import os, re, json, time
from pathlib import Path
import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
NH = {"Authorization": f"Bearer {os.environ['NOTION_API_KEY']}",
      "Notion-Version": "2022-06-28", "Content-Type": "application/json"}
DB = os.environ["NOTION_DATABASE_ID"]
CV = os.environ["CANDIDATE_CV_PATH"]
EMAIL = os.environ["CANDIDATE_EMAIL"]
FIRST = os.environ["CANDIDATE_FIRST_NAME"]
LAST = os.environ["CANDIDATE_LAST_NAME"]
CHECKED = ROOT / ".ft_checked.json"
LOG = open(ROOT / "ft_log.txt", "a", encoding="utf-8")


def log(m):
    line = f"[{time.strftime('%H:%M:%S')}] {m}"
    print(line, flush=True); LOG.write(line + "\n"); LOG.flush()


def fetch_ft():
    out, cur = [], None
    while True:
        b = {"filter": {"property": "Statut", "select": {"equals": "À postuler"}}, "page_size": 100}
        if cur:
            b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query", headers=NH, json=b, timeout=30).json()
        for p in r["results"]:
            ent = "".join(t["plain_text"] for t in p["properties"].get("Entreprise", {}).get("title", []))
            link = p["properties"].get("Link", {}).get("url") or ""
            if "candidat.francetravail.fr/offres" in link:
                out.append({"id": p["id"], "ent": ent, "link": link})
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    return out


def set_postulee(pid, note):
    requests.patch(f"https://api.notion.com/v1/pages/{pid}", headers=NH,
                   json={"properties": {"Statut": {"select": {"name": "Postulée"}},
                         "Notes": {"rich_text": [{"text": {"content": note[:1900]}}]}}}, timeout=20)


def process(ctx, o):
    pg = ctx.new_page()
    try:
        pg.goto(o["link"], wait_until="domcontentloaded", timeout=35000)
        pg.wait_for_timeout(2500)
        body = pg.inner_text("body")[:3000].lower()
        if any(k in body for k in ["offre n'est plus", "n'est plus disponible", "expirée", "supprimée"]):
            pg.close(); return "expired"
        btn = pg.locator("a:has-text('Postuler'):visible, button:has-text('Postuler'):visible").first
        if not btn.count():
            pg.close(); return "no_button"
        btn.click(); pg.wait_for_timeout(4000)  # laisser le popup partenaire se rendre (sinon faux no_softy)
        softy = pg.locator("text=SOFTY").first
        if not softy.count():
            # autre partenaire / candidature directe non gérée
            pg.close(); return "no_softy"
        n_before = len(ctx.pages)
        softy.click(); pg.wait_for_timeout(5000)
        # la page Softy s'ouvre dans un nouvel onglet
        t = ctx.pages[-1]
        if "softy" not in (t.url or "").lower():
            pg.close(); return "no_softy_tab"
        # CV + attente analyse
        fi = t.locator("input[type=file]").first
        if fi.count() and os.path.exists(CV):
            fi.set_input_files(CV); t.wait_for_timeout(7000)
        else:
            t.close(); pg.close(); return "no_cv_field"
        # Prénom / Nom / Email (par placeholder du template Softy)
        try:
            t.locator("input[placeholder='Alex']").first.fill(FIRST)
            t.locator("input[placeholder='Martin']").first.fill(LAST)
        except Exception:
            pass
        em = t.locator("input[type=email]").first
        if em.count():
            em.fill(EMAIL)
        # cocher toutes les cases (CGU obligatoire + CVthèque)
        for i in range(t.locator("input[type=checkbox]").count()):
            try:
                t.locator("input[type=checkbox]").nth(i).check(force=True, timeout=3000)
            except Exception:
                pass
        t.wait_for_timeout(500)
        # captcha ?
        if t.locator("iframe[src*='captcha'], .g-recaptcha, .h-captcha").first.count():
            t.close(); pg.close(); return "captcha"
        env = t.locator("button:visible").filter(has_text="Envoyer").first
        if not env.count():
            t.close(); pg.close(); return "no_send_btn"
        env.scroll_into_view_if_needed(); t.wait_for_timeout(400)
        env.click(); t.wait_for_timeout(5000)
        txt = t.inner_text("body").lower()
        ok = any(k in txt for k in ["bien reçu votre candidature", "candidature envoyée",
                                    "candidature a bien", "merci ! nous avons", "a bien été envoyée",
                                    "nous avons bien reçu"])
        t.close(); pg.close()
        return "sent" if ok else "uncertain"
    except Exception as e:
        try:
            pg.close()
        except Exception:
            pass
        raise


def main():
    checked = set(json.load(open(CHECKED))) if CHECKED.exists() else set()
    ERRF = ROOT / ".ft_errcount.json"
    errc = json.load(open(ERRF)) if ERRF.exists() else {}
    offers = [o for o in fetch_ft() if o["id"] not in checked]
    log(f"==== FT/Softy : {len(offers)} offres à traiter (déjà vues: {len(checked)}) ====")
    from collections import Counter
    res = Counter()
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://localhost:9222")
        ctx = b.contexts[0]
        for i, o in enumerate(offers, 1):
            try:
                r = process(ctx, o)
            except Exception as e:
                # Erreur Chrome (crash/navigation) : NE PAS marquer l'offre comme vue
                # -> elle sera re-tentée après relance de Chrome (elle peut être Softy).
                errc[o["id"]] = errc.get(o["id"], 0) + 1
                if errc[o["id"]] >= 2:
                    checked.add(o["id"])  # abandon après 2 échecs -> ne pas boucler dessus
                    log(f"ABANDON (2 échecs) {o['ent'][:22]}")
                else:
                    log(f"ERREUR (retry) {o['ent'][:22]}: {str(e)[:40]}")
                json.dump(list(checked), open(CHECKED, "w"))
                json.dump(errc, open(ERRF, "w"))
                break  # on sort ; la boucle shell relance Chrome et le script reprend
            res[r] += 1
            checked.add(o["id"])
            if r == "sent":
                set_postulee(o["id"], "✅ Candidature envoyée via Softy (France Travail)")
                log(f"ENVOYÉE ✅ [{i}/{len(offers)}] {o['ent'][:40]}")
            else:
                log(f"  {r:12} [{i}/{len(offers)}] {o['ent'][:40]}")
            if i % 5 == 0:
                json.dump(list(checked), open(CHECKED, "w"))
            time.sleep(1)
    json.dump(list(checked), open(CHECKED, "w"))
    log("==== RÉSUMÉ FT : " + ", ".join(f"{k}={v}" for k, v in res.most_common()) + " ====")


if __name__ == "__main__":
    main()
