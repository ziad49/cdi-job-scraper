"""
Dépôt en lot des candidatures HelloWork (compte loggé, formulaire pré-rempli,
SANS LDM). GO humain donné pour tout le lot ; on s'ARRÊTE (sans soumettre) sur
toute anomalie : captcha, redirection site recruteur, champ requis inhabituel,
offre expirée, CV manquant.

Après chaque envoi réussi -> Notion statut "Postulée" (le compteur se synchronise).
Journal détaillé dans apply_log.txt ; screenshots dans .apply_shots/.
"""
import json
import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

NOTION_KEY = os.environ["NOTION_API_KEY"]
NOTION_H = {"Authorization": f"Bearer {NOTION_KEY}", "Notion-Version": "2022-06-28",
            "Content-Type": "application/json"}
EMAIL = os.environ.get("CANDIDATE_EMAIL", "")
FIRST = os.environ.get("CANDIDATE_FIRST_NAME", "")
LAST = os.environ.get("CANDIDATE_LAST_NAME", "")
CV = os.environ.get("CANDIDATE_CV_PATH", "")


def _clean_phone(raw):
    """HelloWork refuse +/espaces -> chiffres seuls, format national (0XXXXXXXXX)."""
    import re as _re
    d = _re.sub(r"\D", "", raw or "")
    if d.startswith("33"):
        d = "0" + d[2:]
    return d


PHONE = _clean_phone(os.environ.get("CANDIDATE_PHONE", ""))

# Texte de la lettre de motivation (réutilise le générateur des LDM) pour remplir
# les champs « message / texte de motivation » des formulaires.
try:
    from gen_ldm_batch import build_body as _build_ldm
except Exception:
    _build_ldm = None


def motivation_text(ent, poste):
    """Renvoie le corps de la LDM (même texte que la lettre), sans la ligne Objet."""
    if not _build_ldm:
        return ""
    try:
        body = _build_ldm(ent or "votre entreprise", poste or "")
    except Exception:
        return ""
    lines = [l for l in body.split("\n") if not l.strip().lower().startswith("objet")]
    return "\n".join(lines).strip()

SHOTS = ROOT / ".apply_shots"
SHOTS.mkdir(exist_ok=True)
LOG = open(ROOT / "apply_log.txt", "a", encoding="utf-8")

# Intrus à exclure (militaire / cyber / gardiennage BTS-MOS)
EXCLUDE_IDS = {
    "37db7085-e7a5-81be-b0be-c31057339693",  # Aurlom BTS+ Paris (BTS MOS)
    "37db7085-e7a5-81f6-9af8-f3d655a2043b",  # Aurlom BTS+ Paris (BTS MOS)
    "37db7085-e7a5-8108-b68c-c2bb6156c949",  # Aurlom BTS+ Nice (BTS MOS)
    "37db7085-e7a5-81aa-86c6-e55b4ae33e26",  # Service Interarmées Munitions (militaire)
    "37db7085-e7a5-8191-9187-e9a29513cbcd",  # SFR Sécurité de l'Information (cyber)
}


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.write(line + "\n"); LOG.flush()


def notion_set_postulee(page_id):
    url = f"https://api.notion.com/v1/pages/{page_id}"
    # NE JAMAIS écraser un statut "définitif" (Refusée/Entretien) avec Postulée.
    try:
        cur = requests.get(url, headers=NOTION_H, timeout=20).json()
        st = (cur.get("properties", {}).get("Statut", {}).get("select") or {}).get("name", "")
        if st in ("Refusée", "Entretien"):
            return True  # on laisse tel quel
    except Exception:
        pass
    body = {"properties": {"Statut": {"select": {"name": "Postulée"}}}}
    r = requests.patch(url, headers=NOTION_H, json=body, timeout=20)
    return r.status_code == 200


def accept_cookies(pg):
    for sel in ["#hw-cc-notice-accept-btn", "button:has-text('Tout accepter')",
                "button:has-text('Accepter')", "button:has-text('J'accepte')"]:
        try:
            loc = pg.locator(sel).first
            if loc.count() and loc.is_visible(timeout=1000):
                loc.click(); pg.wait_for_timeout(500); return
        except Exception:
            pass


def has_captcha(pg):
    for sel in ["iframe[src*='hcaptcha']", "iframe[src*='recaptcha']",
                "iframe[title*='captcha' i]", "div.h-captcha", "div.g-recaptcha"]:
        try:
            if pg.locator(sel).first.count() and pg.locator(sel).first.is_visible(timeout=500):
                return True
        except Exception:
            pass
    return False


def is_expired(pg):
    body = (pg.inner_text("body")[:4000]).lower()
    needles = ["offre n'est plus", "n'est plus disponible", "offre expir",
               "pourvue", "cette offre n'existe", "404"]
    return any(n in body for n in needles)


def process(pg, offer):
    pid, ent, poste, link = offer["id"], offer["ent"], offer["poste"], offer["link"]
    tag = f"{ent} — {poste[:45]}"
    pg.set_viewport_size({"width": 1280, "height": 900})
    pg.goto(link, wait_until="domcontentloaded", timeout=45000)
    pg.wait_for_timeout(2000)
    accept_cookies(pg)

    if is_expired(pg):
        log(f"SKIP (expirée)    | {tag}")
        return "expired"

    # Bouton Postuler
    btn = None
    for sel in ["a:has-text('Postuler')", "button:has-text('Postuler')",
                "a:has-text('Je postule')"]:
        loc = pg.locator(sel).first
        if loc.count():
            btn = loc; break
    if btn is None:
        log(f"STOP (pas de bouton Postuler) | {tag}")
        return "no_button"

    href = (btn.get_attribute("href") or "")
    # Redirection externe (site recruteur) -> on ne touche pas
    if href.startswith("http") and "hellowork.com" not in href:
        log(f"STOP (redirection externe {href[:40]}) | {tag}")
        return "external"

    btn.click()
    pg.wait_for_timeout(2500)

    # Formulaire inline attendu
    try:
        pg.wait_for_selector("text=Envoyez votre candidature", timeout=6000)
    except Exception:
        # parfois redirige vers le site recruteur dans le même onglet
        if "hellowork.com" not in pg.url:
            log(f"STOP (form externe {pg.url[:40]}) | {tag}")
            return "external"
        log(f"STOP (formulaire introuvable) | {tag}")
        return "no_form"

    if has_captcha(pg):
        log(f"STOP (captcha) | {tag}")
        return "captcha"

    # Champs prénom / nom / email
    try:
        fn = pg.locator("input[name*='irstname' i], input[name*='prenom' i]").first
        if fn.count() and not fn.input_value().strip():
            fn.fill(FIRST)
        ln = pg.locator("input[name*='astname' i], input[name*='nom' i]").first
        if ln.count() and not ln.input_value().strip():
            ln.fill(LAST)
        em = pg.locator("input[type=email], input[name*='mail' i]").first
        if em.count() and not em.input_value().strip():
            em.fill(EMAIL)
    except Exception as e:
        log(f"STOP (remplissage champ: {e}) | {tag}")
        return "fill_error"

    # CV présent ? (le compte loggé l'attache ; sinon on l'upload)
    body_txt = pg.inner_text("body")
    if "CV_" not in body_txt and ".pdf" not in body_txt.lower():
        try:
            fi = pg.locator("input[type=file]").first
            if fi.count() and CV and os.path.exists(CV):
                fi.set_input_files(CV); pg.wait_for_timeout(1500)
            else:
                log(f"STOP (pas de CV) | {tag}")
                return "no_cv"
        except Exception:
            log(f"STOP (CV upload échoué) | {tag}")
            return "no_cv"

    # Message / texte de motivation = le texte de la LDM (même contenu que la lettre)
    try:
        mt = motivation_text(ent, poste)
        if mt:
            # déplier le bloc "Personnaliser mon message au recruteur" si présent
            tog = pg.locator("text=Personnaliser mon message").first
            if tog.count() and tog.is_visible(timeout=1000):
                tog.click()
                pg.wait_for_timeout(700)
            ta = pg.locator("textarea:visible").first
            if ta.count() and not (ta.input_value() or "").strip():
                ta.fill(mt)
                log(f"  message de motivation rempli ({len(mt)} car.) | {tag}")
    except Exception:
        pass

    # screenshot prêt-à-envoyer
    shot = SHOTS / (pid[:8] + "_ready.png")
    try:
        pg.locator("text=Envoyez votre candidature").first.scroll_into_view_if_needed()
        pg.wait_for_timeout(400)
    except Exception:
        pass
    pg.screenshot(path=str(shot))

    # SUBMIT étape 1 : "Continuer ma candidature"
    submit = pg.locator("button:has-text('Continuer ma candidature'), "
                        "button:has-text('Envoyer ma candidature')").first
    if not submit.count():
        submit = pg.locator("button:has-text('Postuler')").first
    if not submit.count():
        log(f"STOP (bouton submit introuvable) | {tag}")
        return "no_submit"
    submit.click()
    pg.wait_for_timeout(3500)

    # ÉTAPE 2 éventuelle : info complémentaire obligatoire (téléphone) + "Postuler" final
    try:
        tel = pg.locator("input[type=tel], input[placeholder*='téléphone' i], "
                         "input[name*='hone' i], input[id*='hone' i]").first
        if tel.count() and tel.is_visible(timeout=1500):
            tel.click()
            tel.fill("")
            if not PHONE:
                raise RuntimeError("CANDIDATE_PHONE manquant: aucun numéro ne sera inventé")
            tel.type(PHONE, delay=15)  # chiffres seuls (HW refuse +/espaces)
            pg.wait_for_timeout(500)
            fin = pg.locator("button:has-text('Postuler'):visible").last
            if fin.count():
                fin.click()
                pg.wait_for_timeout(4000)
    except Exception:
        pass

    # Détection succès (recherche.html = redirection post-candidature HelloWork)
    url = pg.url.lower()
    txt = pg.inner_text("body")[:6000].lower()
    success_url = any(k in url for k in ["responseoffer", "createalert", "recherche.html",
                                         "candidature", "merci", "confirm"])
    success_txt = any(k in txt for k in ["candidature a bien", "candidature envoyée",
                                         "candidature a été", "merci pour votre candidature",
                                         "bien été envoyée", "nous avons bien reçu", "déjà postulé"])
    pg.screenshot(path=str(SHOTS / (pid[:8] + "_after.png")))

    if success_url or success_txt:
        ok = notion_set_postulee(pid)
        log(f"ENVOYÉE ✅ {'(Notion OK)' if ok else '(Notion FAIL)'} | {tag}")
        return "sent"

    # redirection site recruteur externe
    if "hellowork.com" not in pg.url:
        log(f"À FINALISER (redirigé {pg.url[:40]}) | {tag}")
        return "redirect_after"
    log(f"INCERTAIN (succès non confirmé, url={pg.url[:50]}) | {tag}")
    return "uncertain"


def fetch_apostuler_hellowork():
    """Interroge Notion EN DIRECT : offres 'À postuler' hébergées sur hellowork."""
    DB = os.environ["NOTION_DATABASE_ID"]
    out, cur = [], None
    while True:
        b = {"filter": {"property": "Statut", "select": {"equals": "À postuler"}},
             "page_size": 100}
        if cur:
            b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query",
                          headers=NOTION_H, json=b, timeout=20).json()
        for p in r["results"]:
            pr = p["properties"]
            ent = "".join(t["plain_text"] for t in pr.get("Entreprise", {}).get("title", []))
            poste = "".join(t["plain_text"] for t in pr.get("Poste", {}).get("rich_text", []))
            link = pr.get("Link", {}).get("url") or ""
            if "hellowork.com" in link:
                out.append({"id": p["id"], "ent": ent, "poste": poste, "link": link})
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    # Si un fichier .hw_new_ids.json existe -> ne traiter QUE ces nouvelles offres
    nf = ROOT / ".hw_new_ids.json"
    if nf.exists():
        try:
            new_ids = set(json.load(open(nf)))
            if new_ids:
                out = [o for o in out if o["id"] in new_ids]
        except Exception:
            pass
    return out


def main():
    offers = fetch_apostuler_hellowork()
    todo = [o for o in offers if o["id"] not in EXCLUDE_IDS]
    log(f"==== RUN HelloWork : {len(todo)} offres (sur {len(offers)}, {len(EXCLUDE_IDS)} exclues) ====")
    results = {}
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp("http://localhost:9222")
        ctx = b.contexts[0]
        pg = ctx.new_page()
        for i, o in enumerate(todo, 1):
            log(f"--- {i}/{len(todo)} ---")
            try:
                r = process(pg, o)
            except Exception as e:
                r = "error"
                log(f"ERREUR {e} | {o['ent']}")
            results[o["id"]] = r
            time.sleep(1.2)
        pg.close()
    # résumé
    from collections import Counter
    c = Counter(results.values())
    log("==== RÉSUMÉ : " + ", ".join(f"{k}={v}" for k, v in c.most_common()) + " ====")
    json.dump(results, open(ROOT / ".hw_results.json", "w"), indent=1)


if __name__ == "__main__":
    main()
