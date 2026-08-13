"""
Génère une lettre de motivation tailorisée (PDF) pour CHAQUE offre 'À postuler',
l'enregistre dans candidatures/lettres/, et note '📝 LDM générée' dans Notion.

Méthode VOUS-JE-NOUS, accroche adaptée au type de poste (HSE / qualité /
environnement / QSE), accents Unicode, identité depuis .env, note Chili/e-mail.

Usage : .venv/bin/python gen_ldm_batch.py
"""
import os
import re
import unicodedata

import requests
from dotenv import load_dotenv
from fpdf import FPDF

ROOT = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(ROOT, ".env"))
K = os.environ["NOTION_API_KEY"]; DB = os.environ["NOTION_DATABASE_ID"]
NH = {"Authorization": f"Bearer {K}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"}
NAME = os.environ.get("CANDIDATE_FULL_NAME", "Prénom Nom")
ADDR = os.environ.get("CANDIDATE_ADDRESS", "")
EMAIL = os.environ.get("CANDIDATE_EMAIL", "")
PHONE = os.environ.get("CANDIDATE_PHONE", "")
LETTRES = os.path.join(ROOT, "candidatures", "lettres")

_FONTS = ["/System/Library/Fonts/Supplemental/Arial.ttf",
          "/System/Library/Fonts/Supplemental/Times New Roman.ttf"]


def font_path():
    for f in _FONTS:
        if os.path.exists(f):
            return f
    raise FileNotFoundError("police TTF Unicode introuvable")


def role_type(poste):
    p = poste.lower()
    if any(k in p for k in ["qhse", "qse", "hsse", "santé sécurité", "sante securite", "sse", "ehs"]):
        return "qhse"
    if any(k in p for k in ["hse", "sécurité", "securite", "prévention", "prevention", "préventeur", "preventeur"]):
        return "hse"
    if any(k in p for k in ["environnement", "rse", "développement durable"]):
        return "env"
    if any(k in p for k in ["qualité", "qualite"]):
        return "qualite"
    return "qhse"


def vous_paragraph(rt):
    return {
        "hse": "Vous recherchez un alternant capable d'animer la prévention des risques au quotidien : évaluer les risques professionnels, faire vivre les démarches santé-sécurité, sensibiliser les équipes et veiller à la conformité réglementaire.",
        "qualite": "Vous recherchez un alternant capable de faire vivre votre démarche qualité : audits, amélioration continue, suivi des indicateurs, conformité aux référentiels et accompagnement des équipes vers l'excellence opérationnelle.",
        "env": "Vous recherchez un alternant capable de piloter vos enjeux environnementaux et RSE : conformité réglementaire, réduction des impacts, démarches de management environnemental et sensibilisation des équipes.",
        "qhse": "Vous recherchez un alternant capable de faire vivre votre système QHSE au quotidien : analyses de risques, audits, conformité réglementaire, animation de la culture sécurité et amélioration continue.",
    }[rt]


# Affinité marque sincère pour les grandes marques connues (key = sous-chaîne du nom).
BRAND_AFFINITY = [
    (["volvo"], "Depuis longtemps, Volvo incarne à mes yeux la marque qui a fait de la sécurité son ADN — au point d'avoir offert la ceinture trois points au monde entier. Postuler ici, c'est rejoindre l'entreprise qui a, en grande partie, inspiré ma vocation."),
    (["michelin"], "Michelin n'est pas seulement le leader mondial du pneu : c'est une marque qui place la sécurité et l'innovation au cœur de la mobilité, et que j'admire de longue date."),
    (["danone"], "La mission de Danone — « apporter la santé par l'alimentation au plus grand nombre » — me parle depuis des années : c'est l'une des rares marques à prouver que performance industrielle et responsabilité avancent ensemble."),
    (["schneider"], "Schneider Electric est pour moi LA référence de la transition énergétique et de l'industrie durable — un groupe que je suis avec admiration depuis mes débuts d'ingénieur."),
    (["chanel"], "Chanel incarne une exigence d'excellence et un savoir-faire d'exception que j'admire de longue date — une rigueur qui fait écho à celle que je m'impose en qualité et en sécurité."),
    (["hermes", "hermès"], "Hermès, maison d'exception au savoir-faire inégalé, incarne une exigence de qualité et de transmission que j'admire profondément."),
    (["thales"], "Thales, par sa maîtrise des technologies critiques et son exigence de fiabilité absolue, est un groupe qui m'inspire de longue date."),
    (["carrefour"], "Carrefour, acteur majeur de la distribution et de la transition alimentaire, est une enseigne que je connais et apprécie depuis toujours."),
    (["framatome"], "Framatome, au cœur du nucléaire civil et d'une énergie bas-carbone, incarne pour moi une industrie où la sûreté n'est jamais une option — exactement le terrain qui me passionne."),
    (["pierre fabre"], "Les Laboratoires Pierre Fabre, par leur engagement dermo-cosmétique et leur modèle d'entreprise responsable, sont une marque que j'admire de longue date."),
    (["sanofi"], "Sanofi, acteur mondial de la santé, est une entreprise dont la mission et l'exigence qualité me parlent depuis longtemps."),
    (["eiffage"], "Eiffage, bâtisseur des grands ouvrages français — du viaduc de Millau aux gares du Grand Paris — est un groupe dont les réalisations m'impressionnent de longue date."),
    (["vinci"], "VINCI, par l'ampleur de ses ouvrages et son exigence de sécurité sur chantier, est un groupe que j'admire de longue date."),
    (["equans"], "EQUANS, acteur clé des services techniques et de la transition énergétique, est une marque que je suis avec un réel intérêt."),
    (["valeo", "forvia", "faurecia"], "Acteur de pointe de l'électrification et des technologies automobiles, votre groupe est un équipementier que j'admire pour sa capacité d'innovation."),
    (["lafarge", "holcim"], "Lafarge, pionnier des matériaux de construction bas-carbone, incarne une industrie qui se réinvente — un défi qui me motive profondément."),
    (["yoplait", "savencia", "bel "], "Acteur reconnu de l'agroalimentaire, votre marque conjugue exigence qualité et sécurité alimentaire — un univers qui me passionne."),
    (["dassault"], "Dassault Systèmes, référence mondiale du logiciel industriel et du jumeau numérique, est un groupe dont l'excellence technologique m'inspire de longue date."),
    (["ariane"], "ArianeGroup, fleuron de l'aérospatial européen, incarne une exigence de sûreté et de précision qui force l'admiration."),
    (["auchan"], "Auchan, acteur historique de la distribution, est une enseigne que je connais et apprécie de longue date."),
    (["volvo", "renault truck"], "Volvo Group, marque dont la sécurité est l'ADN, est l'entreprise qui a inspiré ma vocation."),
    (["o-i", "verallia"], "Acteur majeur de l'emballage, votre groupe conjugue performance industrielle et exigence qualité — un terrain qui me motive."),
    (["ceva"], "Ceva Santé Animale, acteur mondial de la santé animale, est une entreprise à la mission concrète que j'apprécie particulièrement."),
    (["legrand"], "Legrand, leader mondial des infrastructures électriques et numériques, est un groupe dont l'exigence qualité m'inspire."),
    (["socotec", "apave", "bureau veritas"], "Acteur de référence de la maîtrise des risques et de la conformité, votre groupe œuvre précisément dans le métier qui me passionne."),
    (["arkema"], "Arkema, leader des matériaux de spécialité, incarne une chimie où la sécurité des procédés et la maîtrise des risques sont absolument centrales — exactement le terrain qui me passionne."),
    (["engie"], "ENGIE, acteur majeur de la transition énergétique, porte un projet — accélérer vers la neutralité carbone — qui résonne profondément avec mon engagement d'ingénieur QHSE."),
    (["cea"], "Le CEA, à la pointe de la recherche et du nucléaire, incarne une exigence de sûreté absolue que j'admire et dans laquelle je me reconnais pleinement."),
    (["technicatome", "technicatome"], "TechnicAtome, au cœur de la propulsion nucléaire, incarne une culture de la sûreté sans compromis — précisément l'exigence qui anime mon projet professionnel."),
    (["essilor", "luxottica"], "EssilorLuxottica, leader mondial de l'optique au service de la vue de milliards de personnes, conjugue mission de santé et excellence industrielle d'une façon qui m'inspire."),
    (["sodexo"], "Sodexo, par son engagement pour la qualité de vie et la sécurité au quotidien de millions de personnes, porte des valeurs qui rejoignent les miennes."),
    (["schindler"], "Schindler, leader mondial de la mobilité urbaine, place la sécurité des personnes au cœur de chaque installation — une exigence qui fait écho à ma vocation."),
    (["john cockerill"], "John Cockerill, par son histoire industrielle et son virage vers les énergies décarbonées, incarne une industrie qui se réinvente — un défi qui me motive."),
    (["stef"], "STEF, spécialiste de la logistique du froid, place la maîtrise de la chaîne et la sécurité alimentaire au cœur de son métier — un univers exigeant qui me passionne."),
    (["kaefer"], "KAEFER, expert de l'isolation et des services industriels, intervient là où la sécurité sur site est primordiale — exactement le terrain où je veux exercer."),
    (["wienerberger"], "Wienerberger, leader des matériaux de construction durables, conjugue performance industrielle et responsabilité environnementale, un équilibre qui me motive."),
    (["sncf"], "La SNCF, par l'ampleur de son réseau et sa culture de la sécurité ferroviaire, incarne une exigence du quotidien que j'admire profondément."),
    (["ratp"], "La RATP, au service de la mobilité de millions de voyageurs, fait de la sécurité une exigence de chaque instant — un terrain qui me passionne."),
    (["veolia", "suez"], "Acteur majeur de la transformation écologique, votre groupe œuvre pour préserver les ressources — une mission qui donne tout son sens à mon métier."),
    (["saint-gobain", "saint gobain"], "Saint-Gobain, référence mondiale des matériaux durables, conjugue innovation et responsabilité d'une façon que j'admire de longue date."),
    (["adp", "aéroports de paris", "aeroports de paris"], "Le Groupe ADP, au carrefour de millions de voyageurs, fait de la sûreté et de la sécurité une exigence permanente — un univers qui me passionne."),
    (["safran"], "Safran, fleuron de l'aéronautique, incarne une exigence de fiabilité et de sécurité sans compromis qui force mon admiration."),
    (["edf"], "EDF, pilier d'une électricité bas-carbone, porte une exigence de sûreté qui donne tout son sens à mon engagement d'ingénieur QHSE."),
]


def brand_sentence(entreprise):
    e = unicodedata.normalize("NFKD", entreprise.lower()).encode("ascii", "ignore").decode()
    for keys, sentence in BRAND_AFFINITY:
        if any(unicodedata.normalize("NFKD", k.lower()).encode("ascii", "ignore").decode() in e for k in keys):
            return sentence
    return ""


def accroche(entreprise, rt):
    if rt in ("hse", "qhse"):
        return (f"Réduire les accidents sur un site industriel ne se décrète pas : cela se construit, jour après jour, "
                f"au plus près des équipes. C'est précisément cette conviction de terrain qui m'attire chez {entreprise}, "
                f"où l'exigence en matière de sécurité rejoint ce qui anime mon projet professionnel.")
    if rt == "qualite":
        return (f"La qualité ne se contrôle pas seulement, elle se construit avec les équipes, au cœur des process. "
                f"C'est cette approche concrète et collective qui m'attire chez {entreprise} et qui correspond à mon parcours QHSE.")
    return (f"Concilier performance industrielle et responsabilité environnementale est l'un des grands défis de notre époque. "
            f"C'est cet engagement, porté par {entreprise}, qui résonne avec mon projet d'ingénieur QHSE.")


def build_body(entreprise, poste):
    rt = role_type(poste)
    poste_clean = re.sub(r"\s*[-–]\s*(h/f|f/h|f/m).*$", "", poste, flags=re.I).strip() or poste
    bs = brand_sentence(entreprise)
    brand_para = ("\n\n" + bs) if bs else ""
    return f"""Objet : Candidature — {poste_clean} (alternance) — dès octobre 2026

Madame, Monsieur,

{accroche(entreprise, rt)}{brand_para}

{vous_paragraph(rt)} Ces missions sont exactement le cœur de mon parcours, et c'est avec enthousiasme que je souhaite les mettre au service de vos équipes.

Élève ingénieur QHSE en 5ᵉ année (Master 2, niveau Bac+5) à l'ESAIP (Angers), j'ai déjà mis ces compétences en pratique sur le terrain. Lors de mon expérience de chargé HSE chez INFRAPRO, j'ai mené des analyses de risques (AMDEC, évaluations des risques professionnels), animé des causeries sécurité et déployé des plans d'action concrets auprès des équipes. Je maîtrise les référentiels ISO 45001, 14001 et 9001 ainsi que le système de management intégré QHSSE, et surtout je sais traduire une exigence réglementaire en gestes simples, adoptés sur le terrain. Rigueur, pédagogie et présence auprès des équipes sont mes repères.

Ensemble, je suis convaincu que nous pourrions ancrer durablement une culture QHSE au sein de vos équipes : un alternant qui ne se contente pas de contrôler, mais qui embarque et fait de la prévention un réflexe partagé.

Je précise que mon numéro de téléphone français n'est pas joignable actuellement (je suis en mobilité internationale au Chili), mais je reste très réactif par e-mail ({EMAIL}) et entièrement disponible pour un entretien en visioconférence.

Je vous prie d'agréer, Madame, Monsieur, l'expression de mes salutations distinguées.

{NAME}
"""


def make_pdf(text, out_pdf):
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, margin=20)
    pdf.add_page()
    pdf.set_margins(25, 25, 25)
    pdf.add_font("uni", "", font_path())
    pdf.set_font("uni", size=11)
    w = pdf.epw
    for line in [NAME, ADDR, f"{EMAIL}  |  {PHONE}", ""]:
        pdf.multi_cell(w, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    for para in text.split("\n"):
        pdf.multi_cell(w, 6, para if para.strip() else " ", new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(out_pdf))


def safe(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9 _-]", "", s).strip()[:40] or "offre"


def main():
    os.makedirs(LETTRES, exist_ok=True)
    rows = []; cur = None
    while True:
        b = {"filter": {"property": "Statut", "select": {"equals": "À postuler"}}, "page_size": 100}
        if cur: b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query", headers=NH, json=b, timeout=20).json()
        for p in r["results"]:
            ent = "".join(t["plain_text"] for t in p["properties"]["Entreprise"]["title"])
            poste = "".join(t["plain_text"] for t in p["properties"].get("Poste", {}).get("rich_text", []))
            notes = "".join(t["plain_text"] for t in p["properties"].get("Notes", {}).get("rich_text", []))
            rows.append({"id": p["id"], "ent": ent, "poste": poste, "notes": notes})
        if not r.get("has_more"): break
        cur = r["next_cursor"]
    print(f"{len(rows)} offres → génération des lettres…", flush=True)

    done = 0
    for o in rows:
        ent = o["ent"] or "Entreprise"
        folder = os.path.join(LETTRES, safe(ent))
        os.makedirs(folder, exist_ok=True)
        fname = f"LDM_{safe(ent)}_{safe(o['poste'])[:24]}_{o['id'][:6]}.pdf".replace(" ", "_")
        out = os.path.join(folder, fname)
        body = build_body(ent, o["poste"])
        try:
            make_pdf(body, out)
            # note Notion : conserver l'existant + ajouter mention LDM
            note = o["notes"]
            if "LDM générée" not in note:
                note = (note + "  |  " if note else "") + f"📝 LDM générée ({fname})"
            requests.patch(f"https://api.notion.com/v1/pages/{o['id']}", headers=NH,
                           json={"properties": {"Notes": {"rich_text": [{"text": {"content": note[:1900]}}]}}}, timeout=20)
            done += 1
            if done % 20 == 0:
                print(f"  …{done}/{len(rows)}", flush=True)
        except Exception as e:
            print(f"  ERR {ent[:20]}: {str(e)[:40]}", flush=True)
    print(f"\n== {done} lettres générées dans {LETTRES} ==", flush=True)


if __name__ == "__main__":
    main()
