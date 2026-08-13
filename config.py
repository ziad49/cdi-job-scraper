"""Configuration centrale.

Toutes les valeurs sensibles et tous les chemins spécifiques à l'utilisateur
viennent de variables d'environnement (charger un `.env` au démarrage, par
exemple via `python-dotenv`). Aucune information personnelle ne doit être
codée en dur ici — voir `.env.example` pour la liste complète.
"""

import os
from pathlib import Path

# Charge le .env du repo dès l'import de config, pour que TOUT module qui
# importe `config` (ex. services/ldm_generator) dispose des CANDIDATE_*,
# même si l'entrypoint n'a pas appelé load_dotenv (scripts ad hoc, tests).
try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except Exception:
    pass


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _path(name: str, default: str = "") -> Path | None:
    """Retourne un Path expand-user / expand-vars, ou None si vide."""
    raw = os.environ.get(name, default).strip()
    if not raw:
        return None
    return Path(os.path.expandvars(os.path.expanduser(raw)))


def _csv(name: str, default: str = "") -> list[str]:
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


# ------------------------------------------------------------------
# 1. Identité candidat
# ------------------------------------------------------------------
CANDIDATE_FULL_NAME = _env("CANDIDATE_FULL_NAME")
CANDIDATE_FIRST_NAME = _env("CANDIDATE_FIRST_NAME")
CANDIDATE_LAST_NAME = _env("CANDIDATE_LAST_NAME")
CANDIDATE_EMAIL = _env("CANDIDATE_EMAIL")
CANDIDATE_PHONE = _env("CANDIDATE_PHONE")
CANDIDATE_CITY = _env("CANDIDATE_CITY")
# Adresse postale multi-ligne (séparer les lignes par \n dans .env).
# Laisser vide pour omettre dans l'en-tête de la LDM.
CANDIDATE_ADDRESS = _env("CANDIDATE_ADDRESS")
CANDIDATE_PORTFOLIO_URL = _env("CANDIDATE_PORTFOLIO_URL")
CANDIDATE_LINKEDIN_URL = _env("CANDIDATE_LINKEDIN_URL")

# Fichiers candidat (paths absolus, optionnels — None si non configurés)
CANDIDATE_CV_PATH = _path("CANDIDATE_CV_PATH")
CANDIDATE_PLAQUETTE_PATH = _path(
    "CANDIDATE_PLAQUETTE_PATH",
    str(Path(__file__).parent / "infos" / "Plaquette_alternance.pdf"),
)
CANDIDATE_LETTRES_DIR = _path(
    "CANDIDATE_LETTRES_DIR",
    str(Path.home() / "Desktop" / "Alternance" / "lettres"),
)

# Profil markdown lu par services/ldm_generator.py pour personnaliser le prompt
CANDIDATE_PROFILE_PATH = _path(
    "CANDIDATE_PROFILE_PATH",
    str(Path(__file__).parent / "profil.md"),
)

# Slug utilisé dans les noms de fichiers générés (ex. LDM_Prenom_Nom.pdf)
CANDIDATE_FILENAME_SLUG = _env(
    "CANDIDATE_FILENAME_SLUG",
    (CANDIDATE_FULL_NAME or "Candidat").replace(" ", "_"),
)

# ------------------------------------------------------------------
# 2. France Travail API
# ------------------------------------------------------------------
FRANCE_TRAVAIL_CLIENT_ID = _env("FRANCE_TRAVAIL_CLIENT_ID")
FRANCE_TRAVAIL_CLIENT_SECRET = _env("FRANCE_TRAVAIL_CLIENT_SECRET")
FRANCE_TRAVAIL_TOKEN_URL = (
    "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
)
FRANCE_TRAVAIL_API_URL = (
    "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
)

# ------------------------------------------------------------------
# 3. Modèles IA (scoring + génération LDM + agent vision)
# ------------------------------------------------------------------
# Gemini : soit via Vertex AI (GCP_PROJECT_ID), soit via clé API directe
# (GEMINI_API_KEY depuis https://aistudio.google.com/apikey).
GCP_PROJECT_ID = _env("GCP_PROJECT_ID")
GCP_LOCATION = _env("GCP_LOCATION", "europe-west1")
GEMINI_API_KEY = _env("GEMINI_API_KEY")
GEMINI_MODEL = _env("GEMINI_MODEL", "gemini-3.6-flash")

# Anthropic (Claude) — utilisé par l'agent de candidature "vision" (optionnel).
ANTHROPIC_API_KEY = _env("ANTHROPIC_API_KEY")
ANTHROPIC_MODEL = _env("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# Groq (inférence LLM rapide, optionnel — fallback scoring).
GROQ_API_KEY = _env("GROQ_API_KEY")
GROQ_MODEL = _env("GROQ_MODEL", "llama-3.3-70b-versatile")

# ------------------------------------------------------------------
# 4. Notion
# ------------------------------------------------------------------
NOTION_API_KEY = _env("NOTION_API_KEY")
# Base "archive" (offres scrapées + scoring). Title=Entreprise, URL=Link, Status=Statut.
NOTION_DATABASE_ID = _env("NOTION_DATABASE_ID")
# Base "pipeline" des candidatures (À postuler / Postulée / Refusée / Expirée).
# Peut être identique à NOTION_DATABASE_ID si tu n'utilises qu'une seule base.
NOTION_PIPELINE_DB_ID = _env("NOTION_PIPELINE_DB_ID") or NOTION_DATABASE_ID

# ------------------------------------------------------------------
# 5. Email
# ------------------------------------------------------------------
SENDGRID_API_KEY = _env("SENDGRID_API_KEY")
EMAIL_TO = _env("EMAIL_TO")
EMAIL_FROM = _env("EMAIL_FROM", "alternance-scraper@example.com")
GMAIL_APP_PASSWORD = _env("GMAIL_APP_PASSWORD")

# ------------------------------------------------------------------
# 6. WTTJ Algolia (clé publique)
# ------------------------------------------------------------------
WTTJ_ALGOLIA_API_KEY = _env(
    "WTTJ_ALGOLIA_API_KEY", "4bd8f6215d0cc52b26430765769e65a0"
)

# ------------------------------------------------------------------
# 7. Recherche & scoring
# ------------------------------------------------------------------
SCORE_THRESHOLD = int(_env("SCORE_THRESHOLD", "55"))
MAX_OFFERS_PER_SOURCE = int(_env("MAX_OFFERS_PER_SOURCE", "200"))
# Pagination commune aux moteurs qui la proposent. Les scrapers appliquent le
# plafond global ci-dessus APRES avoir parcouru les requetes de facon equilibree.
SEARCH_PAGES_PER_QUERY = int(_env("SEARCH_PAGES_PER_QUERY", "2"))
SEARCH_RESULTS_PER_PAGE = int(_env("SEARCH_RESULTS_PER_PAGE", "30"))
# Âge max d'une offre (jours) avant d'être considérée périmée au scraping.
MAX_OFFER_AGE_DAYS = int(_env("MAX_OFFER_AGE_DAYS", "30"))
# Seuil d'alerte : si moins de N offres pertinentes sur un run, log un warning.
MIN_PERTINENT_OFFERS = int(_env("MIN_PERTINENT_OFFERS", "5"))

_DEFAULT_KEYWORDS = (
    "developpeur logiciel,"
    "developpeur backend,"
    "developpeur frontend,"
    "developpeur full stack,"
    "software engineer,"
    "ingenieur developpement,"
    "concepteur developpeur,"
    "developpeur web,"
    "developpeur Java,"
    "developpeur Python,"
    "developpeur PHP,"
    "developpeur JavaScript,"
    "developpeur TypeScript,"
    "developpeur React,"
    "developpeur .NET,"
    "developpeur mobile"
)
SEARCH_KEYWORDS = _csv("SEARCH_KEYWORDS", _DEFAULT_KEYWORDS)

# La zone reste strictement celle du filtre geo existant. Cette liste sert a
# pousser le filtre vers les API qui savent chercher par departement.
SEARCH_DEPARTMENTS = _csv("SEARCH_DEPARTMENTS", "75,92,93,94")

# ------------------------------------------------------------------
# 8. User agents pour scraping
# ------------------------------------------------------------------
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:134.0) Gecko/20100101 Firefox/134.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]
