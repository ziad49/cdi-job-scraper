"""
Génère une lettre de motivation (texte + PDF) avec une VRAIE police Unicode
(accents é è à ç… + apostrophes typographiques ’ rendus correctement).

Pourquoi : fpdf2 avec la police de base "Helvetica" ne gère pas l'Unicode, ce
qui obligeait à retirer accents/apostrophes (lettre française dégradée). On
charge ici une police TTF Unicode du système (Arial) via add_font(uni=True).

Le CORPS de la lettre est construit à partir de profil.md (identité + parcours
QHSE) — voir la section "Modèle de lettre de motivation" de profil.md pour la
structure. Le texte passé en --body est inséré tel quel (UTF-8, accents OK).

Usage :
    .venv/bin/python scripts/make_ldm.py --entreprise "Amazon" \
        --body-file /tmp/ldm.txt   # ou --body "..."
    # → écrit candidatures/lettres/<Entreprise>/LDM_<Nom>.pdf + .txt
    #   et copie dans .playwright-cli-claude/ pour l'upload ATS.
"""
import argparse
import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv
from fpdf import FPDF

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Police Unicode système (macOS). Fallback Times si Arial absent.
_FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
    "/Library/Fonts/Arial.ttf",
]


def _font_path() -> str:
    for f in _FONT_CANDIDATES:
        if os.path.exists(f):
            return f
    raise FileNotFoundError("Aucune police TTF Unicode trouvée (Arial/Times).")


def make_pdf(text: str, out_pdf: Path) -> None:
    name = os.environ.get("CANDIDATE_FULL_NAME", "")
    addr = os.environ.get("CANDIDATE_ADDRESS", "")
    email = os.environ.get("CANDIDATE_EMAIL", "")
    phone = os.environ.get("CANDIDATE_PHONE", "")

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, margin=20)
    pdf.add_page()
    pdf.set_margins(25, 25, 25)
    pdf.add_font("uni", "", _font_path(), uni=True)   # police Unicode
    pdf.set_font("uni", size=11)
    w = pdf.epw

    # new_x/new_y : ramène le curseur à la marge gauche + ligne suivante
    # (sinon fpdf2 2.x garde le curseur à droite et le texte déborde).
    header = [name, addr, f"{email}  |  {phone}", ""]
    for line in header:
        pdf.multi_cell(w, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    for para in text.split("\n"):
        pdf.multi_cell(w, 6, para if para.strip() else " ",
                       new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(out_pdf))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--entreprise", required=True)
    ap.add_argument("--body")
    ap.add_argument("--body-file")
    ap.add_argument("--no-copy", action="store_true")
    args = ap.parse_args()

    if args.body_file:
        text = Path(args.body_file).read_text(encoding="utf-8").strip() + "\n"
    elif args.body:
        text = args.body.strip() + "\n"
    else:
        print("Fournir --body ou --body-file", file=sys.stderr)
        sys.exit(1)

    lettres_dir = Path(os.environ.get(
        "CANDIDATE_LETTRES_DIR", str(ROOT / "candidatures" / "lettres")))
    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in args.entreprise).strip()
    out_dir = lettres_dir / safe
    out_dir.mkdir(parents=True, exist_ok=True)

    last = (os.environ.get("CANDIDATE_FULL_NAME", "Candidat")).replace(" ", "_")
    out_txt = out_dir / f"LDM_{last}.txt"
    out_pdf = out_dir / f"LDM_{last}.pdf"
    out_txt.write_text(text, encoding="utf-8")
    make_pdf(text, out_pdf)
    print(f"[LDM] {out_pdf}  ({out_pdf.stat().st_size//1024} Ko, accents OK)")

    if not args.no_copy:
        sandbox = ROOT / ".playwright-cli-claude"
        sandbox.mkdir(exist_ok=True)
        shutil.copy(out_pdf, sandbox / out_pdf.name)
        shutil.copy(out_txt, sandbox / "ldm_text.txt")
        print(f"[COPY] -> {sandbox}")


if __name__ == "__main__":
    main()
