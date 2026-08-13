"""
Scanner de réponses aux candidatures (Gmail IMAP → Notion).

Lit la boîte Gmail du candidat, repère les emails de REFUS et d'ENTRETIEN,
les matche aux entreprises de la feuille « Postulée » dans Notion, et met à jour
le statut (« Refusée ») ou pose une alerte entretien.

Usage :
    .venv/bin/python scan_reponses.py             # applique les changements
    .venv/bin/python scan_reponses.py --dry-run   # aperçu sans rien écrire
    .venv/bin/python scan_reponses.py --jours 60  # fenêtre de scan (défaut 45j)

Branchement Gmail = GMAIL_USER + GMAIL_APP_PASSWORD (déjà dans .env, comme l'OTP).
"""
import argparse
import os
import re
import sys
import unicodedata

import requests
from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(ROOT, ".env"))
sys.path.insert(0, ROOT)

from services.gmail_reader import search_messages  # noqa: E402

NOTION_KEY = os.environ["NOTION_API_KEY"]
NOTION_DB = os.environ["NOTION_DATABASE_ID"]
NH = {"Authorization": f"Bearer {NOTION_KEY}", "Notion-Version": "2022-06-28",
      "Content-Type": "application/json"}

# --- Détection ---
REJET_PATTERNS = [
    r"n['e ]?a pas été retenue?", r"pas été retenue?", r"n['e ]?avons pas retenu",
    r"non retenue?", r"ne donnerons? pas suite", r"ne pas donner suite",
    r"ne (?:sera|donnera) pas (?:donné|donnée )?suite", r"pourvu[e]? par un autre",
    r"n['e ]?(?:allons|allions) pas (?:y )?donner (?:une )?suite",
    # « ne correspond/convient [malheureusement/pas] pas » : adverbe optionnel intercalé
    r"ne (?:convient|correspond)(?: \w+){0,2} pas", r"(?:profil|candidature|il) ne (?:convient|correspond)",
    r"ne pouvoir (?:y )?donner (?:une )?suite",
    r"un autre candidat", r"d['e ]autres candidats", r"au regret",
    r"nous regrettons", r"regret de vous informer", r"ne pas poursuivre",
    r"candidature n['e ]?(?:a|est) pas",
    # EN
    r"not been selected", r"not to move forward", r"other candidate",
    r"regret to inform", r"unfortunately", r"decided not to", r"will not be",
]
# Signal CONCRET d'entretien : il faut une vraie démarche de planification,
# pas juste le mot "entretien" (qui apparaît dans les accusés conditionnels).
CONCRETE_ITW = [
    r"vos? disponibilit[ée]s?", r"votre disponibilit[ée]", r"vos cr[ée]neaux", r"\bcr[ée]neau", r"calendly", r"doodle",
    r"confirmer votre pr[ée]sence", r"convoqu", r"(?:nous )?(?:souhaitons|aimerions|voudrions) vous (?:rencontrer|recevoir)",
    r"vous (?:recevoir|rencontrer) en entretien", r"recevoir en entretien",
    r"demande d['e ]?entretien", r"entretien (?:demain|le \d|ce |cette |la semaine|lundi|mardi|mercredi|jeudi|vendredi)",
    r"merci de (?:nous )?(?:indiquer|communiquer|pr[ée]ciser|choisir|proposer|confirmer)",
    r"(?:me |nous )?confirmer votre disponibilit",
    r"proposer (?:un|plusieurs) (?:cr[ée]neau|rendez)", r"r[ée]server un cr[ée]neau",
    r"rendez-vous (?:est|a [ée]t[ée]|fix[ée]|le \d)", r"entretien (?:est|aura lieu|le \d|pr[ée]vu|fix[ée])",
    r"(?:pr[ée]sentiel ou|ou )?visioconf[ée]rence", r"format souhait[ée]",
    r"your availability", r"book a (?:slot|time)", r"schedule (?:an|your) interview",
    r"would like to (?:invite|schedule)", r"invite you (?:to|for) an interview",
]
# Formulations CONDITIONNELLES / futures = PAS un vrai entretien (accusé déguisé)
CONDITIONAL_ITW = [
    r"si vos comp[ée]tences", r"si votre profil", r"si votre candidature (?:est|correspond|retenue)",
    r"si nous (?:retenons|donnons)", r"vous contactera", r"vous recontacter",
    r"reviendrons vers vous", r"pourrai(?:t|ent) vous contacter", r"sera amen[ée]",
    r"transmis(?:es)? aux services", r"[ée]tudions votre candidature", r"en cours d['e ]?[ée]tude",
    r"un membre de notre [ée]quipe", r"if your (?:skills|profile|application)",
]
# acquittements (NE PAS traiter comme refus si pas de motif de rejet)
ACK_ONLY = [r"bien reçu votre candidature", r"avons bien reçu", r"accusé de réception",
            r"remercions de l['e ]?int[ée]r[êe]t", r"remercions d['e ]avoir pos[ée]",
            r"merci (?:pour|de) votre candidature", r"votre candidature a bien [ée]t[ée]",
            r"we have received your application", r"thank you for (?:applying|your application)"]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


# mots à retirer du nom d'entreprise pour obtenir un "cœur" matchable
_STOP = ["france", "groupe", "group", "sa", "sas", "sarl", "cb", "advisory",
         "assurances", "aema", "et", "compagnie", "de", "la", "le", "les",
         # génériques : ne doivent JAMAIS servir de cœur (matcheraient tout)
         "entreprise", "non", "precisee", "precise", "societe", "groupement",
         "institut", "centre", "formation", "regional", "regionale"]


def core_name(ent: str) -> str:
    """Cœur normalisé du nom d'entreprise (>=4 car.). Vide si nom trop générique."""
    toks = re.split(r"[^A-Za-zÀ-ÿ0-9]+", ent)
    toks = [t for t in toks if t and _norm(t) not in _STOP and len(_norm(t)) >= 3]
    return _norm(toks[0]) if toks else ""  # "" => offre non matchable (évite faux positifs)


def _clean(body: str) -> str:
    """Retire HTML, blobs base64 et longs tokens (images encodées) qui polluent le matching."""
    b = re.sub(r"<[^>]+>", " ", body)                 # balises HTML
    b = re.sub(r"data:image[^\s\"']+", " ", b)        # images base64 inline
    b = re.sub(r"\S{40,}", " ", b)                    # très longs tokens (base64/urls)
    b = re.sub(r"\s+", " ", b)
    return b


def classify(subject: str, body: str) -> str:
    txt = (subject + "\n" + _clean(body)).lower()
    if any(re.search(p, txt) for p in REJET_PATTERNS):
        return "refus"
    # ENTRETIEN = signal CONCRET de planification ET pas de formulation conditionnelle.
    # (les accusés type SmartRecruiters disent « si… un membre vous contactera pour
    #  planifier un entretien » → conditionnel → ce n'est PAS un entretien.)
    concrete_itw = any(re.search(p, txt) for p in CONCRETE_ITW)
    is_conditional = any(re.search(p, txt) for p in CONDITIONAL_ITW)
    is_ack = any(re.search(p, txt) for p in ACK_ONLY)
    if concrete_itw and not is_conditional:
        return "entretien"
    if is_ack or is_conditional:
        return "accuse"
    return "autre"


def fetch_postulees():
    """Toutes les candidatures actives (Postulée) : (id, ent, poste, core)."""
    out, cur = [], None
    while True:
        b = {"filter": {"property": "Statut", "select": {"equals": "Postulée"}}, "page_size": 100}
        if cur:
            b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{NOTION_DB}/query",
                          headers=NH, json=b, timeout=20).json()
        for p in r["results"]:
            ent = "".join(t["plain_text"] for t in p["properties"]["Entreprise"]["title"])
            poste = "".join(t["plain_text"] for t in p["properties"].get("Poste", {}).get("rich_text", []))
            out.append({"id": p["id"], "ent": ent, "poste": poste, "core": core_name(ent)})
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    return out


def set_status(page_id, statut, note):
    requests.patch(f"https://api.notion.com/v1/pages/{page_id}", headers=NH,
                   json={"properties": {"Statut": {"select": {"name": statut}},
                                        "Notes": {"rich_text": [{"text": {"content": note[:1900]}}]}}},
                   timeout=20)


def add_note(page_id, note):
    requests.patch(f"https://api.notion.com/v1/pages/{page_id}", headers=NH,
                   json={"properties": {"Notes": {"rich_text": [{"text": {"content": note[:1900]}}]}}},
                   timeout=20)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jours", type=int, default=45, help="fenêtre de scan en jours")
    ap.add_argument("--heures", type=float, default=None, help="fenêtre en heures (prioritaire sur --jours)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=400)
    args = ap.parse_args()

    minutes = int(args.heures * 60) if args.heures else args.jours * 24 * 60
    fen = f"{args.heures} dernières heures" if args.heures else f"{args.jours} derniers jours"
    print(f"Scan Gmail des {fen}…", flush=True)
    msgs = search_messages(since_minutes=minutes, limit=args.limit)
    print(f"  {len(msgs)} emails récupérés.", flush=True)

    postulees = fetch_postulees()
    print(f"  {len(postulees)} candidatures 'Postulée' à surveiller.\n", flush=True)

    refus_marques, entretiens, a_verifier = 0, 0, []
    seen_ids = set()

    for m in msgs:
        kind = classify(m.subject, m.body)
        if kind in ("autre", "accuse"):
            continue
        blob = _norm(f"{m.subject} {m.sender} {m.body}")
        # entreprises dont le cœur du nom apparaît dans l'email
        hits = [p for p in postulees if p["core"] and len(p["core"]) >= 4 and p["core"] in blob]
        # dédup par id
        hits = [h for h in hits if h["id"] not in seen_ids]
        # si plusieurs offres de la même entreprise : départager par un mot distinctif du poste
        if len(hits) > 1:
            STOP = {"alternance", "alternant", "alternante", "apprenti", "apprentie", "apprentissage",
                    "stage", "h", "f", "hf", "fh", "le", "la", "de", "en", "et", "des", "du", "un"}
            narrowed = []
            for h in hits:
                toks = [w for w in re.split(r"[^a-z0-9]+", _norm(h["poste"])) if len(w) >= 4 and w not in STOP]
                if any(w in blob for w in toks):
                    narrowed.append(h)
            if len(narrowed) == 1:
                hits = narrowed
        label = "REFUS" if kind == "refus" else "ENTRETIEN"
        if len(hits) == 1:
            h = hits[0]
            seen_ids.add(h["id"])
            if kind == "refus":
                note = f"❌ REFUS (email {m.date.strftime('%d/%m')} de {m.sender[:40]})"
                if not args.dry_run:
                    set_status(h["id"], "Refusée", note)
                refus_marques += 1
                print(f"  ❌ REFUS    | {h['ent'][:24]:24} | {h['poste'][:34]}", flush=True)
            else:
                note = f"📅 ENTRETIEN / réponse positive (email {m.date.strftime('%d/%m')})"
                if not args.dry_run:
                    set_status(h["id"], "Entretien", note)
                entretiens += 1
                print(f"  📅 ENTRETIEN| {h['ent'][:24]:24} | {h['poste'][:34]}", flush=True)
        elif len(hits) == 0:
            a_verifier.append((label, m.subject[:50], m.sender[:35]))
        else:
            a_verifier.append((label + "(ambigu)", m.subject[:45], "+".join(h["ent"][:12] for h in hits[:3])))

    print(f"\n=== RÉSUMÉ ===")
    print(f"  Refus marqués 'Refusée' : {refus_marques}")
    print(f"  Entretiens détectés     : {entretiens}")
    if a_verifier:
        print(f"  À VÉRIFIER manuellement (email refus/entretien non matché à une candidature) : {len(a_verifier)}")
        for lab, subj, who in a_verifier[:15]:
            print(f"     [{lab}] {subj} — {who}")
    if args.dry_run:
        print("\n(DRY-RUN : aucun changement écrit dans Notion.)")


if __name__ == "__main__":
    main()
