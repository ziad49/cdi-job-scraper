"""
Déduplication PRUDENTE de la base Notion.

Règle de sécurité (incident 16/06) : un backup complet existe déjà
(.backup_dedup_20260616.json) et on SAUVEGARDE les IDs archivés AVANT d'archiver.

Doublon = MÊME entreprise + poste normalisé quasi-identique (préfixe 18 car).
Les offres distinctes d'un même groupe (Schneider, ADP...) ont des postes
différents -> PAS touchées.

On GARDE la page au meilleur statut (Entretien > Postulée/Refusée > À postuler >
Expirée). On archive les autres (réversible via Corbeille Notion, IDs sauvegardés).

Usage:
    python dedup.py            # aperçu seulement (n'archive rien)
    python dedup.py --apply    # archive réellement
"""
import os, re, sys, json, unicodedata, requests
from collections import defaultdict
from dotenv import load_dotenv

load_dotenv(".env")
K = os.environ["NOTION_API_KEY"]; DB = os.environ["NOTION_DATABASE_ID"]
H = {"Authorization": f"Bearer {K}", "Notion-Version": "2022-06-28",
     "Content-Type": "application/json"}
TITLE = "Entreprise"  # propriété renommée (plus d'espace final)
APPLY = "--apply" in sys.argv

# Refusée > Postulée : pour une même offre dupliquée, le refus est la vérité.
PRIO = {"Entretien": 6, "Refusée": 5, "Postulée": 4, "À postuler": 2,
        "Expirée": 1, "": 0}


def norm(s):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", (s or "").lower())
                  .encode("ascii", "ignore").decode())


def sig_poste(s):
    """Signature stricte du poste : on neutralise accents/espaces/ponctuation
    ET les marqueurs de genre (H/F, F/H) pour que seuls les postes RÉELLEMENT
    identiques matchent. Les rôles distincts d'un même groupe restent séparés."""
    n = norm(s)
    return n.replace("hf", "").replace("fh", "")


def fetch_all():
    rows, cur = [], None
    while True:
        b = {"page_size": 100}
        if cur:
            b["start_cursor"] = cur
        r = requests.post(f"https://api.notion.com/v1/databases/{DB}/query",
                          headers=H, json=b, timeout=30).json()
        for p in r["results"]:
            pr = p["properties"]
            ent = "".join(t["plain_text"] for t in pr.get(TITLE, {}).get("title", []))
            poste = "".join(t["plain_text"] for t in pr.get("Poste", {}).get("rich_text", []))
            st = (pr.get("Statut", {}).get("select") or {}).get("name", "")
            rows.append({"id": p["id"], "ent": ent, "poste": poste, "st": st})
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    return rows


def main():
    rows = fetch_all()
    print(f"Total pages: {len(rows)}")
    groups = defaultdict(list)
    skipped_noent = 0
    for r in rows:
        if not norm(r["ent"]) or norm(r["ent"]) == "entreprisenonprecisee":
            # entreprise vide/générique : TROP RISQUÉ de dédupliquer sur le poste
            # seul (postes génériques partagés par plusieurs sociétés) -> on ignore.
            skipped_noent += 1
            continue
        key = (norm(r["ent"]), sig_poste(r["poste"]))
        groups[key].append(r)
    print(f"(ignorées car entreprise vide/générique : {skipped_noent})")

    to_archive = []
    for key, items in groups.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda x: PRIO.get(x["st"], 0), reverse=True)
        keep = items[0]
        drop = items[1:]
        print(f"\n[{keep['ent'] or '??'}] garder: {keep['poste'][:40]} ({keep['st']})")
        for d in drop:
            print(f"    archiver: {d['poste'][:40]} ({d['st']})  {d['id']}")
            to_archive.append(d["id"])

    print(f"\n>>> {len(to_archive)} pages à archiver (doublons)")
    json.dump(to_archive, open(".dedup_to_archive.json", "w"))
    print(">>> IDs sauvegardés dans .dedup_to_archive.json")

    if not APPLY:
        print("\n(aperçu — relance avec --apply pour archiver réellement)")
        return

    ok = 0
    for pid in to_archive:
        r = requests.patch(f"https://api.notion.com/v1/pages/{pid}",
                           headers=H, json={"archived": True}, timeout=20)
        if r.status_code == 200:
            ok += 1
        else:
            print("ERR archive", pid, r.status_code)
    print(f"\nArchivées: {ok}/{len(to_archive)} (restaurables via Corbeille + .dedup_to_archive.json)")


if __name__ == "__main__":
    main()
