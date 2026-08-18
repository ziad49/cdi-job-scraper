"""Legacy batch LDM generator.

The candidate content is delegated to ``services.ldm_generator`` so this
script cannot diverge from the current ``profil.md``. Running ``main()`` reads
and updates Notion; importing ``build_body`` is local and side-effect free.
"""

import os
import re
import unicodedata

import requests
from dotenv import load_dotenv
from fpdf import FPDF

from services.ldm_generator import _build_template_body, _clean_poste_title


ROOT = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(ROOT, ".env"))
K = os.environ.get("NOTION_API_KEY", "")
DB = os.environ.get("NOTION_DATABASE_ID", "")
NH = {
    "Authorization": f"Bearer {K}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}
NAME = os.environ.get("CANDIDATE_FULL_NAME", "Candidat")
ADDR = os.environ.get("CANDIDATE_ADDRESS", "")
EMAIL = os.environ.get("CANDIDATE_EMAIL", "")
PHONE = os.environ.get("CANDIDATE_PHONE", "")
LETTRES = os.path.join(ROOT, "candidatures", "lettres")

_FONTS = [
    "C:/Windows/Fonts/arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
]


def font_path():
    for candidate in _FONTS:
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError("police TTF Unicode introuvable")


def build_body(entreprise, poste):
    """Build a CDI letter using only the current candidate profile."""
    poste_clean = _clean_poste_title(poste)
    body = _build_template_body(entreprise, poste)
    return (
        f"Objet : Candidature — {poste_clean} — CDI\n\n"
        "Madame, Monsieur,\n\n"
        f"{body}\n\n"
        "Je vous prie d’agréer, Madame, Monsieur, l’expression de mes salutations distinguées.\n\n"
        f"{NAME}"
    )


def make_pdf(text, out_pdf):
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, margin=20)
    pdf.add_page()
    pdf.set_margins(25, 25, 25)
    pdf.add_font("uni", "", font_path())
    pdf.set_font("uni", size=11)
    width = pdf.epw
    for line in [NAME, ADDR, f"{EMAIL}  |  {PHONE}", ""]:
        pdf.multi_cell(width, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    for paragraph in text.split("\n"):
        pdf.multi_cell(
            width,
            6,
            paragraph if paragraph.strip() else " ",
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.output(str(out_pdf))


def safe(value):
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9 _-]", "", value).strip()[:40] or "offre"


def main():
    if not K or not DB:
        raise RuntimeError("NOTION_API_KEY / NOTION_DATABASE_ID manquants")
    os.makedirs(LETTRES, exist_ok=True)
    rows = []
    cursor = None
    while True:
        body = {
            "filter": {"property": "Statut", "select": {"equals": "À postuler"}},
            "page_size": 100,
        }
        if cursor:
            body["start_cursor"] = cursor
        response = requests.post(
            f"https://api.notion.com/v1/databases/{DB}/query",
            headers=NH,
            json=body,
            timeout=20,
        ).json()
        for page in response["results"]:
            company = "".join(
                text["plain_text"] for text in page["properties"]["Entreprise"]["title"]
            )
            position = "".join(
                text["plain_text"]
                for text in page["properties"].get("Poste", {}).get("rich_text", [])
            )
            notes = "".join(
                text["plain_text"]
                for text in page["properties"].get("Notes", {}).get("rich_text", [])
            )
            rows.append(
                {"id": page["id"], "ent": company, "poste": position, "notes": notes}
            )
        if not response.get("has_more"):
            break
        cursor = response["next_cursor"]

    print(f"{len(rows)} offres → génération des lettres…", flush=True)
    done = 0
    for offer in rows:
        company = offer["ent"] or "Entreprise"
        folder = os.path.join(LETTRES, safe(company))
        os.makedirs(folder, exist_ok=True)
        filename = (
            f"LDM_{safe(company)}_{safe(offer['poste'])[:24]}_{offer['id'][:6]}.pdf"
        ).replace(" ", "_")
        output = os.path.join(folder, filename)
        try:
            make_pdf(build_body(company, offer["poste"]), output)
            note = offer["notes"]
            if "LDM générée" not in note:
                note = (note + "  |  " if note else "") + f"📝 LDM générée ({filename})"
            requests.patch(
                f"https://api.notion.com/v1/pages/{offer['id']}",
                headers=NH,
                json={
                    "properties": {
                        "Notes": {"rich_text": [{"text": {"content": note[:1900]}}]}
                    }
                },
                timeout=20,
            )
            done += 1
        except Exception as exc:
            print(f"  ERR {company[:20]}: {str(exc)[:80]}", flush=True)
    print(f"\n== {done} lettres générées dans {LETTRES} ==", flush=True)


if __name__ == "__main__":
    main()
