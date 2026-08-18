"""
services/ldm_generator.py — Générateur de Lettre de Motivation PDF personnalisée.

V2: Utilise Gemini pour générer un corps de lettre personnalisé à partir de la
description complète de l'offre + profil candidat. Fallback sur template si
pas de description ou si Gemini échoue.

Dépendances : fpdf2, google-genai
"""

import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

from fpdf import FPDF

import config

log = logging.getLogger("ldm_generator")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Nom de fichier dérivé de config.CANDIDATE_FULL_NAME.
_LDM_FILENAME = "LDM_" + (config.CANDIDATE_FULL_NAME or "Candidat").replace(" ", "_") + ".pdf"
OUTPUT_PATH = PROJECT_ROOT / _LDM_FILENAME
# Dossier où sont rangées les LDM générées (config via CANDIDATE_LETTRES_DIR).
LETTRES_DIR = config.CANDIDATE_LETTRES_DIR or (PROJECT_ROOT / "lettres")


def _load_profile_text() -> str:
    """Lit le profil candidat depuis profil.md (CANDIDATE_PROFILE_PATH).

    Toutes les infos personnelles du candidat vivent dans profil.md — jamais
    en dur dans ce fichier. Copie profil.example.md → profil.md et remplis-le.
    """
    path = config.CANDIDATE_PROFILE_PATH
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            pass
    return (
        "===== PROFIL DU CANDIDAT =====\n"
        "*Non renseigné — copiez profil.example.md vers profil.md et remplissez-le.*"
    )

# Max body length to guarantee the letter fits on 1 PDF page.
# With 10.5pt Helvetica, 25mm margins, header+footer take ~100mm,
# leaving ~180mm for body ≈ ~33 lines ≈ ~2000 chars.
MAX_BODY_CHARS = 1900




def _clean_poste_title(poste: str) -> str:
    poste_clean = re.sub(
        r"^Alternance\s*[-–]\s*\d+\s*(?:ans?|mois)\s*[-–]\s*",
        "",
        poste,
        flags=re.IGNORECASE,
    ).strip()
    # Strip trailing H/F, F/H, (H/F), (F/H) and variants
    poste_clean = re.sub(r"\s*[\(\[]?\s*[HF]\s*/\s*[HF]\s*[\)\]]?\s*$", "", poste_clean, flags=re.IGNORECASE)
    # Strip any trailing dashes, spaces, or hyphens that remain after suffix removal
    poste_clean = re.sub(r"[\s\-–—]+$", "", poste_clean).strip()
    return poste_clean


def _format_date_fr() -> str:
    """Date au format français : 'le 6 avril 2026'."""
    mois = [
        "", "janvier", "février", "mars", "avril", "mai", "juin",
        "juillet", "août", "septembre", "octobre", "novembre", "décembre",
    ]
    now = datetime.now()
    return f"le {now.day} {mois[now.month]} {now.year}"


# ══════════════════════════════════════════════════════════════════════
#  GEMINI — Personalized letter body generation
# ══════════════════════════════════════════════════════════════════════

_LDM_SYSTEM_PROMPT = """Tu es un rédacteur expert de lettres de motivation pour des postes CDI en développement logiciel.

Tu dois rédiger UNIQUEMENT le corps de la lettre, en français professionnel, personnalisé à l'offre, en utilisant le profil candidat ci-dessous.

{{CANDIDATE_PROFILE}}

Objectif :
- respecter exactement le projet professionnel décrit dans le profil courant ;
- valoriser les expériences et compétences réelles du candidat ;
- adapter la lettre aux technologies, missions et contexte de l'offre ;
- ne jamais inventer de compétences, d'expériences ou de résultats.

Structure recommandée :
1. Accroche courte et spécifique au poste.
2. Pourquoi l'entreprise et le poste correspondent au projet professionnel.
3. Expériences et compétences pertinentes du candidat.
4. Projection dans le poste et motivation à rejoindre l'équipe.
5. Disponibilité pour un échange.

SOURCE DE VÉRITÉ :
- toutes les technologies, formations et expériences doivent provenir du profil injecté ci-dessus ;
- sélectionner uniquement les éléments du profil pertinents pour l'offre ;
- ne donner la priorité à aucune technologie ou expérience si le profil courant ne la mentionne pas.

INTERDICTIONS :
- ne jamais mentionner un scraper, bot ou outil d'automatisation de candidatures ;
- ne jamais inventer une compétence absente du profil ;
- ne jamais parler d'alternance, apprentissage ou contrat de professionnalisation ;
- ne jamais parler de QHSE si l'offre ne le demande pas ;
- ne jamais utiliser des informations provenant d'un ancien profil candidat.

RÈGLES :
- 250 à 350 mots maximum ;
- ton professionnel, naturel et concret ;
- commencer par "Madame, Monsieur,";
- terminer par une formule de politesse ;
- personnalisation forte à partir de la description de l'offre.
"""


def _generate_body_gemini(entreprise: str, poste: str, description: str) -> str | None:
    """Generate personalized letter body using Gemini. Returns text or None on failure."""
    try:
        from google import genai
        from google.genai.types import GenerateContentConfig, HttpOptions, ThinkingConfig
        import config

        import os
        sa_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or os.environ.get("VERTEX_SERVICE_ACCOUNT_JSON")
        if sa_path and os.path.exists(sa_path) and config.GCP_PROJECT_ID:
            # Vertex AI via service account JSON (preferred, no quota issue)
            from google.oauth2 import service_account
            creds = service_account.Credentials.from_service_account_file(
                sa_path, scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
            client = genai.Client(
                vertexai=True,
                project=config.GCP_PROJECT_ID,
                location=config.GCP_LOCATION,
                credentials=creds,
                http_options=HttpOptions(api_version="v1"),
            )
        elif config.GEMINI_API_KEY:
            # AI Studio API (free tier 20 req/jour — limité)
            client = genai.Client(api_key=config.GEMINI_API_KEY)
        else:
            # Fallback Vertex AI ADC (requiert gcloud auth)
            client = genai.Client(
                vertexai=True,
                project=config.GCP_PROJECT_ID,
                location=config.GCP_LOCATION,
                http_options=HttpOptions(api_version="v1"),
            )

        generation_config = GenerateContentConfig(
            system_instruction=[_LDM_SYSTEM_PROMPT.replace("{{CANDIDATE_PROFILE}}", _load_profile_text())],
            temperature=0.4,
            max_output_tokens=2048,
            # Desactive le mode "thinking" de Gemini 2.5 qui consomme les tokens
            # avant de produire la sortie -> texte direct, plus rapide et plus long
            thinking_config=ThinkingConfig(thinking_budget=0),
        )

        # If anonymized (France Travail), instruct Gemini not to name the company
        entreprise_for_prompt = entreprise
        anon_note = ""
        if _is_anonymous_company(entreprise):
            entreprise_for_prompt = "(anonymisée par France Travail)"
            anon_note = (
                "\n\nIMPORTANT : Cette offre est ANONYMISÉE (le nom de l'entreprise n'est pas révélé). "
                "Tu DOIS donc :\n"
                "- NE PAS mentionner 'Entreprise non précisée' ni utiliser un nom inventé\n"
                "- Utiliser des formulations neutres : 'votre entreprise', 'votre structure', 'vos équipes', 'votre organisation'\n"
                "- L'accroche doit s'appuyer sur le TYPE DE MISSION (et non sur le nom de l'entreprise) : ex. 'L'opportunité de contribuer à [missions précises décrites dans l'offre] correspond...'\n"
            )

        user_prompt = f"""Rédige le corps de la lettre de motivation pour cette offre :

ENTREPRISE : {entreprise_for_prompt}
POSTE : {poste}

DESCRIPTION COMPLÈTE DE L'OFFRE :
{description[:5000]}
{anon_note}
Rappel : MAXIMUM 1800 caractères, 4-5 paragraphes, personnalisé à cette offre."""

        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=user_prompt,
                    config=generation_config,
                )
                body = (resp.text or "").strip()

                # Clean up: remove any "Madame, Monsieur" or politesse that Gemini might add
                body = re.sub(r"^Madame,?\s*Monsieur,?\s*\n*", "", body, flags=re.IGNORECASE)
                body = re.sub(
                    r"\n*Je vous prie d'agréer.*$", "", body, flags=re.IGNORECASE | re.DOTALL
                )
                body = re.sub(
                    r"\n*Veuillez agréer.*$", "", body, flags=re.IGNORECASE | re.DOTALL
                )
                body = body.strip()

                # Enforce max length — truncate at last sentence boundary
                if len(body) > MAX_BODY_CHARS:
                    truncated = body[:MAX_BODY_CHARS]
                    last_period = truncated.rfind(".")
                    if last_period > MAX_BODY_CHARS * 0.6:
                        body = truncated[:last_period + 1]
                    else:
                        body = truncated

                if len(body) > 200:
                    log.info(f"Gemini LDM: {len(body)} chars for {entreprise}")
                    return body

                log.warning(f"Gemini LDM too short ({len(body)} chars), retrying...")

            except Exception as exc:
                err = str(exc)
                if attempt < 2 and any(kw in err for kw in ("503", "429", "RESOURCE_EXHAUSTED")):
                    time.sleep(2 ** (attempt + 1))
                else:
                    raise

    except Exception as exc:
        log.warning(f"Gemini LDM generation failed: {exc}")

    return None


# ══════════════════════════════════════════════════════════════════════
#  TEMPLATE FALLBACK — used when no description or Gemini fails
# ══════════════════════════════════════════════════════════════════════


def _profile_section(profile: str, title: str) -> list[str]:
    """Return the lines below a level-2 Markdown heading."""
    lines = profile.splitlines()
    wanted = title.casefold()
    inside = False
    result = []
    for line in lines:
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip().casefold() == wanted
            continue
        if inside:
            result.append(line.rstrip())
    return result


def _plain_profile_line(line: str) -> str:
    line = re.sub(r"^#{1,6}\s*", "", line.strip())
    line = re.sub(r"^[-*]\s*", "", line)
    line = line.replace("**", "").replace("`", "")
    return line.strip().strip("*").strip()


def _fallback_profile_facts(profile: str) -> tuple[str, str, str]:
    """Extract current objective, recent experience and skills for the fallback."""
    objective_lines = [
        _plain_profile_line(line)
        for line in _profile_section(profile, "Objectif")
        if _plain_profile_line(line)
    ]
    objective = " ".join(objective_lines)[:500]

    experience_lines = _profile_section(profile, "Expériences professionnelles")
    experience = []
    for line in experience_lines:
        clean = _plain_profile_line(line)
        if not clean or re.match(
            r"^(?:janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre)\s+\d{4}",
            clean,
            flags=re.IGNORECASE,
        ):
            continue
        experience.append(clean)
        if len(experience) == 3:
            break

    expertise_lines = _profile_section(profile, "Expertises actuelles")
    skills = []
    for line in expertise_lines:
        clean = _plain_profile_line(line)
        if not clean or line.lstrip().startswith("###"):
            continue
        skills.extend(part.strip() for part in clean.split(",") if part.strip())
        if len(skills) >= 12:
            break

    return objective, ". ".join(experience), ", ".join(skills[:12])


def _build_template_body(entreprise: str, poste: str) -> str:
    poste_clean = _clean_poste_title(poste)
    anon = _is_anonymous_company(entreprise)
    target = "votre entreprise" if anon else entreprise
    objective, experience, skills = _fallback_profile_facts(_load_profile_text())

    paragraphs = [
        (
            f"Le poste de {poste_clean} a particulièrement retenu mon attention, "
            f"car il correspond directement à mon projet professionnel."
        ),

        objective or "Mon parcours et mon projet professionnel sont détaillés dans mon profil candidat à jour.",

        (
            f"Mon expérience récente comprend notamment : {experience}."
            if experience else
            "Mes expériences récentes m'ont permis de contribuer à des projets logiciels concrets en équipe."
        ),

        (f"Mes compétences techniques actuelles incluent notamment {skills}." if skills else ""),

        (
            f"Je souhaite aujourd'hui rejoindre {target} en CDI afin de contribuer à des projets techniques concrets, "
            f"continuer à progresser au sein d'une équipe expérimentée et mettre mes compétences en développement logiciel "
            f"au service de produits utiles et bien conçus."
        ),

        (
            "Je serais heureux d'échanger avec vous afin de vous présenter plus en détail mon parcours et ma motivation."
        ),
    ]

    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)


# ══════════════════════════════════════════════════════════════════════
#  PDF RENDERING
# ══════════════════════════════════════════════════════════════════════

def _is_anonymous_company(entreprise: str) -> bool:
    """Detect anonymized employer (e.g. 'Entreprise non précisée' from France Travail)."""
    if not entreprise:
        return True
    e = entreprise.lower().strip()
    return any(token in e for token in ("non précis", "non precis", "sans entreprise", "anonym", "entreprise non"))


def _display_entreprise(entreprise: str) -> str:
    """Return a display-friendly recipient name (anonymizes if needed)."""
    if _is_anonymous_company(entreprise):
        return "Service Recrutement"
    return entreprise


_UNI_FONTS = [
    # Windows
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
    # Linux / WSL
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
    # macOS
    ("/System/Library/Fonts/Supplemental/Arial.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Times New Roman.ttf",
     "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf"),
]


def _setup_fonts(pdf: "FPDF") -> str:
    """Charge une police Unicode et refuse tout repli destructif."""
    import os
    for reg, bold in _UNI_FONTS:
        if os.path.exists(reg):
            pdf.add_font("uni", "", reg)
            pdf.add_font("uni", "B", bold if os.path.exists(bold) else reg)
            return "uni"
    raise RuntimeError(
        "Aucune police TTF Unicode disponible; génération PDF interrompue "
        "pour éviter une conversion destructive en Latin-1"
    )


def _render_pdf(body: str, entreprise: str, poste: str, ville: str, output: Path) -> Path:
    """Render the letter body into a formatted PDF (identité depuis config, accents OK)."""
    import config
    name = config.CANDIDATE_FULL_NAME or "Candidat"
    address = config.CANDIDATE_ADDRESS or ""
    email = config.CANDIDATE_EMAIL or ""
    phone = config.CANDIDATE_PHONE or ""

    from services.utf8_integrity import corruption_reasons

    for label, value in (
        ("body", body), ("entreprise", entreprise), ("poste", poste),
        ("ville", ville), ("name", name), ("address", address),
    ):
        issues = corruption_reasons(value, source=True)
        if issues:
            raise RuntimeError(f"Texte {label} corrompu avant PDF: {', '.join(issues)}")

    entreprise = _display_entreprise(entreprise)

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()
    pdf.set_left_margin(25)
    pdf.set_right_margin(25)
    font = _setup_fonts(pdf)

    effective_width = pdf.w - pdf.l_margin - pdf.r_margin

    # Coordonnées expéditeur
    pdf.set_font(font, size=10)
    pdf.set_text_color(50, 50, 50)
    for line in [name, address, f"{email}  |  {phone}"]:
        if line.strip():
            pdf.cell(0, 5, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(7)

    # Destinataire
    pdf.set_font(font, "B", size=10)
    pdf.set_text_color(30, 30, 30)
    for line in ([entreprise, ville] if ville else [entreprise]):
        pdf.cell(0, 5, line, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    # Date
    pdf.set_font(font, size=10)
    pdf.set_text_color(80, 80, 80)
    pdf.cell(0, 5, _format_date_fr(), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(7)

    # Objet
    pdf.set_font(font, "B", size=10)
    pdf.set_text_color(30, 30, 30)
    poste_clean = _clean_poste_title(poste)
    pdf.cell(0, 5, f"Objet : Candidature – {poste_clean} (CDI)", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    # Formule d'appel
    pdf.set_font(font, size=10.5)
    pdf.set_text_color(30, 30, 30)
    pdf.cell(0, 6, "Madame, Monsieur,", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    # Corps
    pdf.set_font(font, size=10.5)
    pdf.set_text_color(40, 40, 40)
    line_height = 5.3
    for paragraph in body.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph or paragraph.lower().startswith("madame, monsieur"):
            continue
        # ne pas dupliquer la politesse si déjà dans le corps
        if "salutations distinguées" in paragraph.lower() or paragraph.strip() == name:
            continue
        pdf.multi_cell(effective_width, line_height, paragraph, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2.5)

    pdf.ln(2)

    # Politesse
    pdf.set_font(font, size=10.5)
    pdf.multi_cell(
        effective_width, line_height,
        "Je vous prie d'agréer, Madame, Monsieur, l'expression de mes salutations distinguées.",
        new_x="LMARGIN", new_y="NEXT",
    )
    pdf.ln(8)

    # Signature
    pdf.set_font(font, "B", size=10.5)
    pdf.cell(0, 6, name, new_x="LMARGIN", new_y="NEXT")

    if pdf.page_no() > 1:
        log.warning(f"LDM pour {entreprise} fait {pdf.page_no()} pages — corps trop long ({len(body)} car.)")

    pdf.output(str(output))
    return output


# ══════════════════════════════════════════════════════════════════════
#  PUBLIC API
# ══════════════════════════════════════════════════════════════════════

def generate_ldm(
    entreprise: str,
    poste: str,
    ville: str = "",
    description: str = "",
    output_path: str | Path | None = None,
) -> tuple[Path, str]:
    """Generate a personalized cover letter PDF.

    Uses Gemini if a description is provided, falls back to template otherwise.

    Returns:
        (pdf_path, text_body) — the PDF file path and the plain text body
        (for ATS textarea fields).
    """
    output = Path(output_path) if output_path else OUTPUT_PATH

    # Try Gemini-personalized body if we have any description
    body = None
    if description and description.strip():
        body = _generate_body_gemini(entreprise, poste, description)
        if body:
            log.info(f"LDM: Gemini-personalized for {entreprise} ({len(body)} chars)")

    # Fallback to template
    if not body:
        body = _build_template_body(entreprise, poste)
        log.info(f"LDM: template fallback for {entreprise} ({len(body)} chars)")

    # Build the full text version (for ATS textarea: includes salutation + body + politesse)
    text_body = (
        f"Madame, Monsieur,\n\n"
        f"{body}\n\n"
        f"Je vous prie d'agréer, Madame, Monsieur, l'expression de mes salutations distinguées.\n\n"
        f"{config.CANDIDATE_FULL_NAME or 'Candidat'}"
    )

    _render_pdf(body, entreprise, poste, ville, output)
    return output, text_body


def generate_ldm_for_candidature(
    entreprise: str,
    poste: str,
    ville: str = "",
    description: str = "",
) -> tuple[Path, str]:
    """Generate LDM in <LETTRES_DIR>/{Entreprise}/LDM_Candidat.pdf.

    Returns (pdf_path, text_body).
    """
    safe_name = re.sub(r"[^\w\s-]", "", entreprise).strip().replace(" ", "_")
    lettres_subdir = LETTRES_DIR / safe_name
    lettres_subdir.mkdir(parents=True, exist_ok=True)

    output = lettres_subdir / _LDM_FILENAME
    return generate_ldm(
        entreprise=entreprise,
        poste=poste,
        ville=ville,
        description=description,
        output_path=output,
    )


# --- CLI pour test rapide ---
if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    logging.basicConfig(level=logging.INFO)

    path, text = generate_ldm(
        entreprise="TotalEnergies",
        poste="Alternance Data Scientist - Pricing F/H",
        ville="La Défense",
        description="Rejoignez l'équipe Data Science de TotalEnergies pour une alternance de 12 mois. "
                    "Missions : analyse de données de pricing, développement de modèles ML pour "
                    "l'optimisation des stratégies tarifaires, visualisation avec Power BI. "
                    "Stack : Python, scikit-learn, Spark, SQL, Azure. Profil Bac+5 en Data Science.",
    )
    print(f"LDM générée : {path}")
    print(f"Text body ({len(text)} chars):\n{text[:500]}")
