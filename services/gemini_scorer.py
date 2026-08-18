import json
import os
import re
from datetime import datetime, timezone

from google import genai
from google.genai.types import GenerateContentConfig

import config
from models.job_offer import JobOffer
from utils.logger import get_logger
from utils.string_utils import normalize_text

log = get_logger(__name__)

_profil_cache = None
_profil_cache_key = None


def _load_profil() -> str:
    """Load candidate profile from profil.md for use in scoring prompts."""
    global _profil_cache, _profil_cache_key

    candidates = [
        config.CANDIDATE_PROFILE_PATH,
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "profil.md"),
        os.path.join(os.getcwd(), "profil.md"),
        "profil.md",
    ]

    for path in dict.fromkeys(path for path in candidates if path):
        if os.path.exists(path):
            cache_key = (os.path.abspath(path), os.path.getmtime(path))
            if _profil_cache is not None and _profil_cache_key == cache_key:
                return _profil_cache
            with open(path, "r", encoding="utf-8") as f:
                _profil_cache = f.read()
            _profil_cache_key = cache_key
            log.info(f"Profil chargé depuis: {path}")
            return _profil_cache

    log.warning("profil.md introuvable — scoring avec profil par défaut")
    _profil_cache = ""
    _profil_cache_key = None
    return _profil_cache

# Schools/training centers that post offers for their partner companies only.
# These offers are useless if you're not enrolled in the school.
# Normalized (lowercase, no accents) for matching.
SCHOOL_BLACKLIST = [
    "iscod",
    "nexa digital school",
    "aivancity",
    "dsti",
    "dsti school of engineering",
    "epsi",
    "epsi rennes",
    "epsi montpellier",
    "esic",
    "arinfo",
    "arinfo i-maginer",
    "scholia",
    "ecole it",
    "studi",
    "adopt 1 alternant",
]

# Keywords that indicate an école/organisme de formation as the employer
SCHOOL_KEYWORDS = [
    "ecole",
    "school",
    "digital school",
    "formation en alternance",
    "organisme de formation",
]


def _is_school_offer(offer: JobOffer) -> bool:
    """Check if an offer is posted by a known school/training center."""
    norm_company = normalize_text(offer.entreprise)

    # Exact match against blacklist
    if norm_company in SCHOOL_BLACKLIST:
        return True

    # Keyword match in company name
    for kw in SCHOOL_KEYWORDS:
        if kw in norm_company:
            return True

    # Also check title for patterns like "Formation en Alternance ..."
    norm_title = normalize_text(offer.titre)
    if norm_title.startswith("formation en alternance") or "offre d'alternance" in norm_title:
        return True

    return False


# Mots-clés indicateurs de stage (à rejeter absolument)
_STAGE_KEYWORDS = (
    "stage ", " stage", "stage,", "stage.", "stage:", "stage)", "(stage",
    "stagiaire", "internship", "intern ", " pfe ", "(pfe)",
    "stage de fin d", "stage ingenieur", "stage ingénieur",
)
_ALTERNANCE_KEYWORDS = (
    "alternance", "alternant", "apprentissage", "apprenti",
    "professionnalisation", "contrat pro",
)


def _is_stage_offer(offer: JobOffer) -> bool:
    """Détecte les offres de stage, alternance ou apprentissage à rejeter."""

    type_norm = normalize_text(str(offer.type_contrat or "")).lower()
    title_norm = normalize_text(str(offer.titre or "")).lower()

    forbidden_words = [
        "alternance",
        "alternant",
        "apprentissage",
        "apprenti",
        "contrat de professionnalisation",
        "professionnalisation",
        "stage",
        "stagiaire",
        "internship",
    ]

    # On vérifie uniquement le type de contrat et le titre.
    # La description peut mentionner un stage comme expérience demandée,
    # même pour une vraie offre en CDI.
    return any(
        word in type_norm or word in title_norm
        for word in forbidden_words
    )

_SCORING_RULES = """Critères de scoring : le candidat cherche uniquement un CDI en développement logiciel/informatique.
- 85-100 : excellent match avec le profil réel et un poste centré sur le développement logiciel.
- 70-84  : bon match développeur backend, frontend, full-stack, Java, Python, PHP, JavaScript/TypeScript, React, .NET ou mobile.
- 55-69  : poste logiciel pertinent mais compétences ou niveau d'expérience partiellement éloignés du profil.
- 25-54  : lien informatique réel mais développement secondaire, ou écart d'expérience important.
- 0-24   : hors sujet (commercial, RH, finance, support pur, infrastructure pure, QHSE, etc.).

Règles impératives :
- Le contrat doit être un CDI. Stage, alternance, apprentissage, professionnalisation, freelance, CDD et intérim ne sont pas pertinents.
- Ne rejette jamais automatiquement une offre uniquement parce que le titre contient Senior, Lead ou Expert. Évalue l'expérience réellement demandée face au profil.
- N'invente aucune compétence du candidat : utilise uniquement le profil fourni.
- Un titre de développeur/ingénieur logiciel avec une description exploitable doit être évalué, même si la technologie n'est pas dans le titre.
- pertinent = true seulement si score >= au seuil configuré."""


def _build_system_prompt() -> str:
    profil = _load_profil()
    return f"""Tu es un assistant de matching d'offres d'emploi. Tu évalues la pertinence d'une offre CDI par rapport au profil réel d'un candidat.

PROFIL CANDIDAT (CV COMPLET) :
{profil}

ÉVALUE cette offre et retourne UNIQUEMENT un JSON valide (pas de markdown, pas de ```):
{{
  "score": <0-100>,
  "resume": "<résumé de l'offre en 2-3 phrases>",
  "raison_score": "<pourquoi ce score en 1 phrase>",
  "pertinent": <true/false>
}}

{_SCORING_RULES}"""


def _build_batch_system_prompt() -> str:
    profil = _load_profil()
    return f"""Tu es un assistant de matching d'offres d'emploi. Tu évalues la pertinence de PLUSIEURS offres CDI par rapport au profil réel d'un candidat.

PROFIL CANDIDAT (CV COMPLET) :
{profil}

ÉVALUE CHAQUE offre et retourne exactement un résultat par offre, avec le même identifiant.
La réponse doit respecter le schéma JSON imposé par l'API :
[
  {{
    "id": <index de l'offre>,
    "score": <0-100>,
    "decision": <true si le score atteint le seuil, sinon false>,
    "justification": "<justification courte en une phrase>"
  }},
  ...
]

{_SCORING_RULES}"""

AUDIT_PROMPT = """Tu es un expert en recrutement. Je vais te donner une liste d'offres d'emploi déjà filtrées.
Certaines offres sont des DOUBLONS (publiées sur plusieurs sites avec des titres ou noms d'entreprises légèrement différents).

TA MISSION :
Identifier les offres qui sont RÉELLEMENT identiques (même poste, même entreprise, même mission).

RÈGLE DE SÉCURITÉ CRITIQUE :
- Dans le doute, GARDE LES DEUX.
- Si deux offres chez la même entreprise ont des missions différentes (ex: un Data Scientist en Finance et un autre en Marketing), ce ne sont PAS des doublons. GARDE LES DEUX.
- Ne fusionne que si la description et le contexte indiquent clairement qu'il s'agit du MÊME poste.
- Ignore les différences de plateformes (France Travail, WTTJ, etc.).

RETOURNE UNIQUEMENT un JSON listant les groupes d'IDs qui sont des doublons :
{
  "duplicate_groups": [
    [ID_A, ID_B],
    [ID_C, ID_D, ID_E]
  ]
}
Si aucun doublon n'est trouvé, retourne {"duplicate_groups": []}.
"""

BATCH_SIZE = 15
# A malformed batch is retried exactly once before being split. Splits never
# go below two offers, so the discovery pipeline cannot degenerate into one
# Gemini request per offer.
MIN_GEMINI_BATCH_SIZE = 2

_model_cache = None


_GEMINI_MODEL = config.GEMINI_MODEL


# Hard off-topic terms used only after the positive software-title gate.
_REJECT_KW = [
    # RH / Admin
    "expert sinistre", "assistant rh", "ressources humaines", "assistant(e) rh",
    # Commercial / Marketing
    "chargé clientèle", "conseiller commercial", "business developer",
    "commercial sédentaire", "commercial terrain", "vendeur",
    "chargé de communication", "alternant en communication", "alternant.e communication",
    "assistant marketing", "chargé marketing", "marketing digital",
    "social media manager", "community manager", "responsable communication",
    # Achats / Supply chain / Finance / Trésorerie
    "alternant.e achat", "alternant achat", "chargé d'achat", "assistant achat",
    "procure to pay", "p2p", "supply chain", "approvisionnement",
    "alternant.e trésorier", "trésorier", "controle de gestion", "contrôle de gestion",
    "controleur de gestion", "contrôleur de gestion", "comptable",
    # Test produit / Hardware
    "moyens de test", "test produit", "ingénieur test",
    "ingénieur(e) systèmes - produits", "produits communicants",
    "ingénieur d'études - moyens", "ingénieur(e) d'études - moyens",
    "ingénieur(e) d'affaires", "ingénieur d'affaires",
    # Projets / Coordination / Juridique
    "coordonnateur de projets européens",
    "alternant.e juridique", "assistant juridique",
    # Infrastructure/support sans développement logiciel
    "ingénieur réseaux it", "ingénieur réseaux", "réseaux et télécoms",
    "administrateur système", "administrateur réseau",
    "support informatique", "technicien support", "helpdesk",
    # Métiers non-tech / sans rapport
    "infirmier", "infirmière", "aide-soignant", "auxiliaire",
    "professeur", "enseignant", "formateur", "éducateur",
    "vendeuse", "caissier", "serveur", "barman", "barmaid",
    "agent immobilier", "agent commercial", "courtier",
    "chauffeur", "livreur", "manutentionnaire",
    "menuisier", "plombier", "électricien", "soudeur",
    "psychologue", "infirmière puéricultrice", "diététicien",
    "graphiste", "designer ui", "designer ux", "ux/ui",
    "rédacteur", "copywriter", "content manager",
    "comptable", "expert comptable", "expert-comptable",
    "secrétaire", "assistante de direction",
    "production", "manutention", "logistique", "supply chain manager",
    # Hors-tech / business / opérationnel
    "chef de produit", "product owner", "chef de projet bâtiment",
    "consultant en organisation", "consultant rh",
    "audit comptable",
]

# Agrégateurs/cabinets qui repostent les offres d'autres entreprises
# (donnent peu de valeur car l'apply redirige toujours vers l'employeur final)
_AGGREGATOR_COMPANIES = {
    "engagement jeunes", "talents handicap", "meteojob", "studyrama",
    "mydigitalschool", "mydigital school", "myschool", "iscod",
    "studi", "studi cfa", "esic", "esicad",
    "school of business", "challenge business school", "h3 campus",
    "espace formation", "openclassrooms", "openclass rooms",
    "campus academy",
    # France Travail intermédiaires anonymisés
    "entreprise non précisée", "entreprise non precisee", "zz_confidentiel",
}


def _is_aggregator(offer: JobOffer) -> bool:
    """Détecte les agrégateurs/intermédiaires qui repostent des offres."""
    norm = normalize_text(offer.entreprise).strip()
    if not norm:
        return False
    for agg in _AGGREGATOR_COMPANIES:
        if agg in norm:
            return True
    return False


def _is_too_short_description(offer: JobOffer) -> bool:
    """Skip si description trop courte (< 200 chars) — signe d'offre vague/inutile."""
    return len((offer.description or "").strip()) < 200


def _is_too_old(offer: JobOffer, max_days: int = 60) -> bool:
    """Skip si offre publiée il y a plus de max_days jours."""
    if not offer.date_creation:
        return False
    parsed = _parse_date(offer.date_creation)
    if not parsed:
        return False
    age_days = (datetime.now(timezone.utc) - parsed).days
    return age_days > max_days


# Whitelist titre — l'offre DOIT contenir un de ces mots dans son TITRE
# pour ne pas être rejetée. La description peut mentionner IA/ML par
# accident (ex: "Vous utiliserez Python et ML" dans une offre Commercial)
# donc on filtre sur le titre uniquement.
# Couvre : IA / Data / Automatisation — le scope élargi demandé par Prénom.
_TITLE_WHITELIST = [
    "développeur", "developpeur", "developer",
    "front end", "front-end", "frontend",
    "full stack", "full-stack", "fullstack",
    "back end", "back-end", "backend",
    "software engineer",
    "ingénieur logiciel", "ingenieur logiciel",
    "ingénieur développement", "ingenieur developpement",
    "concepteur développeur", "concepteur developpeur",
    "application developer",
    "web developer",
    "java", "javascript", "typescript",
    "react", "reactjs",
    "angular", "angularjs",
    "vue", "vue.js", "vuejs",
    "spring", "spring boot",
    "node", "node.js", "nodejs",
    "php", "laravel",
    "python", ".net", "dotnet", "c#",
    "c++", "golang", "rust", "kotlin", "swift",
    "mobile", "android", "ios", "flutter", "react native",
    "devops", "site reliability engineer", "sre",
    "qa engineer", "test automation", "testeur logiciel", "ingénieur test logiciel",
    "études et développement", "etudes et developpement",
    "web",
]


# Only non-CDI title markers are hard exclusions. Seniority (Senior, Lead,
# Expert, Principal, Staff) deliberately remains for the scorer to assess.
_TITLE_EXCLUDE = [
    # Alternance / stage
    "alternance", "alternant", "apprenti", "apprentissage", "stagiaire", "stage",
]


def _re_word(term: str, text: str) -> bool:
    """Match `term` dans `text` en frontière de mot (évite 'ssi' dans 'missions')."""
    return re.search(r"\b" + re.escape(term) + r"\b", text) is not None


def _title_is_software(offer: JobOffer) -> bool:
    """Return true when the title is software-development related."""
    raw = (offer.titre or "")
    norm = normalize_text(raw).lower()
    for ex in _TITLE_EXCLUDE:
        if _re_word(normalize_text(ex).lower(), norm):
            return False
    padded = " " + norm + " "
    for kw in _TITLE_WHITELIST:
        kw_norm = normalize_text(kw).lower()
        if kw_norm in padded:
            return True
    return False


# Compatibility for existing callers/tests written before the CDI migration.
_title_is_ia = _title_is_software


def _heuristic_score(offer: JobOffer) -> tuple[int, str, str]:
    """Conservative software-development fallback when every LLM is unavailable."""
    title = normalize_text(offer.titre or "").lower()
    haystack = normalize_text(f"{offer.titre} {offer.description}").lower()

    off_topic = [
        "commercial", "marketing", "ressources humaines", "comptable",
        "support informatique", "technicien support", "administrateur reseau",
        "administrateur systeme", "qhse", "hse", "qualite securite",
    ]
    hit_off_topic = next((kw for kw in off_topic if kw in title), None)
    if hit_off_topic:
        return 10, "Titre hors développement logiciel", f"Heuristique: hors-scope '{hit_off_topic}'"

    title_hits = [
        normalize_text(kw).lower()
        for kw in _TITLE_WHITELIST
        if normalize_text(kw).lower() in title
    ]
    tech_terms = [
        "java", "spring", "python", "django", "flask", "php", "symfony",
        "laravel", "javascript", "typescript", "react", "angular", "vue",
        "node", ".net", "dotnet", "c#", "sql", "api", "git", "docker",
    ]
    tech_hits = [kw for kw in tech_terms if kw in haystack]

    if not title_hits:
        score = 25
    else:
        score = 65 + min(20, len(set(tech_hits)) * 3)

    # Seniority is evidence for the scorer, never an automatic rejection.
    if any(word in title for word in ["senior", "lead", "expert", "principal", "staff"]):
        score -= 8

    score = max(0, min(95, score))
    hits = list(dict.fromkeys(title_hits + tech_hits))[:6]
    return (
        score,
        f"Heuristique développement logiciel (LLM indisponible). Signaux: {', '.join(hits) or 'faibles'}",
        "Score de secours fondé sur le titre logiciel et les technologies explicitement citées",
    )


def _init_model():
    """Renvoie un client Gemini. Priorité Vertex (quota large) puis AI Studio (free 20/jour).

    Pour Vertex AI sans gcloud SDK : poser `GOOGLE_APPLICATION_CREDENTIALS=<path>` vers
    un JSON service account téléchargé depuis console.cloud.google.com → IAM → Service Accounts.
    Recommandé : créer un SA `gemini-scorer@<project>.iam.gserviceaccount.com` avec
    rôle `Vertex AI User`, télécharger la clé JSON, mettre `.secrets/vertex-sa.json`
    (chemin gitignored), puis `GOOGLE_APPLICATION_CREDENTIALS=.secrets/vertex-sa.json` dans .env.
    """
    global _model_cache
    if _model_cache is None:
        if config.GCP_PROJECT_ID:
            try:
                # Support explicit service account JSON (no gcloud SDK required)
                sa_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or os.environ.get("VERTEX_SERVICE_ACCOUNT_JSON")
                if sa_path and os.path.exists(sa_path):
                    from google.oauth2 import service_account
                    creds = service_account.Credentials.from_service_account_file(
                        sa_path,
                        scopes=["https://www.googleapis.com/auth/cloud-platform"],
                    )
                    _model_cache = genai.Client(
                        vertexai=True,
                        project=config.GCP_PROJECT_ID,
                        location=config.GCP_LOCATION,
                        credentials=creds,
                    )
                    log.info(f"Vertex AI client initialised via service account JSON: {sa_path}")
                else:
                    _model_cache = genai.Client(
                        vertexai=True,
                        project=config.GCP_PROJECT_ID,
                        location=config.GCP_LOCATION,
                    )
            except Exception as e:
                log.warning(f"Vertex AI init failed: {e}. Fallback sur AI Studio.")
                if config.GEMINI_API_KEY:
                    _model_cache = genai.Client(api_key=config.GEMINI_API_KEY)
                else:
                    raise
        elif config.GEMINI_API_KEY:
            _model_cache = genai.Client(api_key=config.GEMINI_API_KEY)
        else:
            raise RuntimeError("Aucune configuration Gemini : ni GCP_PROJECT_ID ni GEMINI_API_KEY")
    return _model_cache


_groq_client_cache = None
_anthropic_client_cache = None
# Flag global : si Gemini a déjà claqué sur quota, on saute direct sur Groq pour les
# prochaines offres (évite N retries inutiles avec backoff exponentiel).
_gemini_dead_for_session = False
_anthropic_dead_for_session = False
_gemini_unavailable_reason = None


class GeminiBatchValidationError(ValueError):
    """A Gemini response is invalid, partial, duplicated or truncated."""


class GeminiQuotaError(RuntimeError):
    """Gemini quota is exhausted for the remainder of the current run."""


def _init_anthropic_client():
    """Init Anthropic client (lazy). Returns None si pas de clé."""
    global _anthropic_client_cache
    if _anthropic_client_cache is None and config.ANTHROPIC_API_KEY:
        try:
            from anthropic import Anthropic
            _anthropic_client_cache = Anthropic(api_key=config.ANTHROPIC_API_KEY)
        except ImportError:
            log.warning("Anthropic SDK non installé (pip install anthropic)")
            return None
    return _anthropic_client_cache


def _call_anthropic(system_prompt: str, user_prompt: str, max_tokens: int = 1000) -> str:
    """Call Claude Sonnet 4.6. Returns raw text. Raises on failure."""
    client = _init_anthropic_client()
    if client is None:
        raise RuntimeError("Anthropic non configuré (ANTHROPIC_API_KEY manquant)")
    msg = client.messages.create(
        model=config.ANTHROPIC_MODEL,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
        temperature=0.1,
    )
    # API renvoie une liste de content blocks
    return "".join(b.text for b in msg.content if hasattr(b, "text")).strip()


def _score_with_anthropic(offer: JobOffer, system_prompt: str, user_prompt: str) -> bool:
    """Score one offer via Claude. Return True if success."""
    try:
        text = _call_anthropic(system_prompt, user_prompt, max_tokens=600)
        text = _clean_json_text(text)
        result = json.loads(text)
        _apply_llm_result(offer, result, "Claude")
        return True
    except Exception as e:
        log.warning(f"Claude scoring failed for '{offer.titre}': {e}")
        return False


def _init_groq_client():
    """Init Groq client (lazy). Returns None si pas de clé."""
    global _groq_client_cache
    if _groq_client_cache is None and config.GROQ_API_KEY:
        try:
            from groq import Groq
            _groq_client_cache = Groq(api_key=config.GROQ_API_KEY)
        except ImportError:
            log.warning("Groq SDK non installé (pip install groq)")
            return None
    return _groq_client_cache


def _call_groq(prompt: str, max_tokens: int = 1000) -> str:
    """Call Groq llama-3.3-70b. Returns raw text. Raises on failure."""
    client = _init_groq_client()
    if client is None:
        raise RuntimeError("Groq non configuré (GROQ_API_KEY manquant)")
    resp = client.chat.completions.create(
        model=config.GROQ_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
        max_tokens=max_tokens,
    )
    return (resp.choices[0].message.content or "").strip()


def _is_quota_error(e: Exception) -> bool:
    """Detect session-wide Gemini errors that should trigger the fallback once."""
    s = str(e).lower()
    return (
        "429" in s
        or "resource_exhausted" in s
        or "credentials" in s
        or "default_credentials" in s
        or "permission_denied" in s
        or "404" in s
        or "not found" in s
        or "no longer available" in s
    )


def _clean_json_text(text: str) -> str:
    """Remove markdown code fences from Gemini response."""
    text = text.strip()
    if text.startswith("```"):
        # Remove opening fence (e.g. ```json or ```)
        text = re.sub(r"^```\w*\n?", "", text)
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()


_BATCH_RESPONSE_SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "id": {"type": "INTEGER"},
            "score": {"type": "INTEGER", "minimum": 0, "maximum": 100},
            "decision": {"type": "BOOLEAN"},
            "justification": {"type": "STRING"},
        },
        "required": ["id", "score", "decision", "justification"],
    },
}


def _call_gemini_once(
    model,
    prompt: str,
    max_tokens: int = 500,
    *,
    structured: bool = False,
) -> str:
    """Perform one Gemini request; quota errors are never retried here."""
    global _gemini_dead_for_session, _gemini_unavailable_reason
    if _gemini_dead_for_session:
        raise GeminiQuotaError(_gemini_unavailable_reason or "Gemini indisponible pour ce run")

    kwargs = {
        "temperature": 0.1,
        "max_output_tokens": max_tokens,
    }
    if structured:
        kwargs.update(
            response_mime_type="application/json",
            response_schema=_BATCH_RESPONSE_SCHEMA,
        )
    try:
        response = model.models.generate_content(
            model=_GEMINI_MODEL,
            contents=prompt,
            config=GenerateContentConfig(**kwargs),
        )
        return (response.text or "").strip()
    except Exception as exc:
        if _is_quota_error(exc):
            _gemini_dead_for_session = True
            _gemini_unavailable_reason = f"{type(exc).__name__}: {exc}"
            log.error(
                "Gemini quota/auth indisponible pour le reste du run; "
                "aucune nouvelle requête Gemini ne sera envoyée."
            )
            raise GeminiQuotaError(_gemini_unavailable_reason) from exc
        raise


def _call_gemini_with_retry(model, prompt: str, max_tokens: int = 500) -> str:
    """Compatibility helper for the semantic audit: one request, no 429 retry."""
    return _call_gemini_once(model, prompt, max_tokens=max_tokens)


def _apply_llm_result(offer: JobOffer, result: dict, provider: str) -> None:
    """Apply LLM JSON result to an offer."""
    score = int(result["score"])
    if not 0 <= score <= 100:
        raise ValueError(f"score hors limites: {score}")
    decision = result.get("decision", result.get("pertinent"))
    if not isinstance(decision, bool):
        raise ValueError("décision LLM absente ou non booléenne")
    justification = str(
        result.get("justification")
        or result.get("raison_score")
        or ""
    ).strip()
    if not justification:
        raise ValueError("justification LLM absente")
    offer.score_gemini = score
    offer.resume_gemini = str(result.get("resume") or justification)
    offer.raison_score = justification
    offer.pertinent = decision
    offer.scoring_method = provider.lower()
    offer.scoring_status = "accepted" if decision else "rejected"


def _score_with_groq(offer: JobOffer, system_prompt: str, user_prompt: str) -> bool:
    """Score one offer via Groq. Return True if success."""
    try:
        text = _call_groq(system_prompt + "\n\n" + user_prompt, max_tokens=600)
        text = _clean_json_text(text)
        result = json.loads(text)
        _apply_llm_result(offer, result, "Groq")
        return True
    except Exception as e:
        log.warning(f"Groq scoring failed for '{offer.titre}': {e}")
        return False


def _single_offer_prompt(offer: JobOffer) -> tuple[str, str]:
    user_prompt = f"""OFFRE À ÉVALUER :
Titre : {offer.titre}
Entreprise : {offer.entreprise}
Description : {offer.description[:3000]}
Lieu : {offer.ville}
Type de contrat : {offer.type_contrat}
Durée : {offer.duree or "Non précisée"}
Date de début : {offer.date_debut or "Non précisée"}
Date de publication : {offer.date_creation or "Non précisée"}
Source : {offer.source}"""
    return _build_system_prompt(), user_prompt


def _mark_heuristic_unscored(offer: JobOffer, reason: str = "llm_unavailable") -> None:
    """Keep a diagnostic heuristic score without making the offer insertable."""
    score, resume, raison = _heuristic_score(offer)
    offer.score_gemini = score
    offer.resume_gemini = resume
    offer.raison_score = f"{reason}: {raison}"
    offer.pertinent = False
    offer.scoring_method = "heuristic"
    offer.scoring_status = "unscored"


def _score_with_secondary_or_heuristic(offer: JobOffer) -> JobOffer:
    """Try configured secondary LLMs, then retain a fail-closed diagnostic score."""
    global _anthropic_dead_for_session
    system_prompt, user_prompt = _single_offer_prompt(offer)

    if config.ANTHROPIC_API_KEY and not _anthropic_dead_for_session:
        try:
            text = _call_anthropic(system_prompt, user_prompt, max_tokens=600)
            text = _clean_json_text(text)
            _apply_llm_result(offer, json.loads(text), "claude")
            return offer
        except Exception as e:
            err_low = str(e).lower()
            if "429" in err_low or "rate_limit" in err_low or "insufficient_quota" in err_low or "401" in err_low or "403" in err_low:
                if not _anthropic_dead_for_session:
                    log.warning(f"Claude quota/auth indisponible pour ce run : {type(e).__name__}.")
                _anthropic_dead_for_session = True
            else:
                log.warning(f"Claude scoring failed for '{offer.titre}': {e}")

    if config.GROQ_API_KEY and _score_with_groq(offer, system_prompt, user_prompt):
        return offer

    _mark_heuristic_unscored(offer)
    return offer


def score_offer(offer: JobOffer, model=None) -> JobOffer:
    """Compatibility entry point; never issues an individual Gemini request."""
    return _score_with_secondary_or_heuristic(offer)


def _build_batch_prompt(batch: list[tuple[int, JobOffer]]) -> str:
    parts = []
    for idx, (_, offer) in enumerate(batch):
        parts.append(
            f"""--- OFFRE {idx} ---
Titre : {offer.titre}
Entreprise : {offer.entreprise}
Description : {offer.description[:1500]}
Lieu : {offer.ville}
Type de contrat : {offer.type_contrat}
Durée : {offer.duree or "Non précisée"}
Date de début : {offer.date_debut or "Non précisée"}
Date de publication : {offer.date_creation or "Non précisée"}
Source : {offer.source}"""
        )
    return _build_batch_system_prompt() + "\n\n" + "\n\n".join(parts)


def _parse_complete_batch(text: str, expected_count: int) -> list[dict]:
    """Validate an all-or-nothing Gemini batch response."""
    try:
        results = json.loads(_clean_json_text(text))
    except (TypeError, json.JSONDecodeError) as exc:
        raise GeminiBatchValidationError(f"JSON invalide ou tronqué: {exc}") from exc
    if not isinstance(results, list):
        raise GeminiBatchValidationError("la réponse racine n'est pas un tableau")
    if len(results) != expected_count:
        raise GeminiBatchValidationError(
            f"batch incomplet: {len(results)}/{expected_count} résultats"
        )

    by_id: dict[int, dict] = {}
    for result in results:
        if not isinstance(result, dict):
            raise GeminiBatchValidationError("un résultat n'est pas un objet")
        try:
            result_id = result["id"]
            score = result["score"]
        except KeyError as exc:
            raise GeminiBatchValidationError(f"id/score invalide: {result!r}") from exc
        if isinstance(result_id, bool) or not isinstance(result_id, int):
            raise GeminiBatchValidationError(f"identifiant non entier: {result_id!r}")
        if isinstance(score, bool) or not isinstance(score, int):
            raise GeminiBatchValidationError(f"score non entier pour id {result_id}: {score!r}")
        decision = result.get("decision")
        justification = result.get("justification")
        if result_id in by_id:
            raise GeminiBatchValidationError(f"identifiant dupliqué: {result_id}")
        if not 0 <= score <= 100:
            raise GeminiBatchValidationError(f"score hors limites pour id {result_id}")
        if not isinstance(decision, bool):
            raise GeminiBatchValidationError(f"décision invalide pour id {result_id}")
        if decision != (score >= config.SCORE_THRESHOLD):
            raise GeminiBatchValidationError(
                f"décision incohérente avec le seuil pour id {result_id}"
            )
        if not isinstance(justification, str) or not justification.strip():
            raise GeminiBatchValidationError(f"justification absente pour id {result_id}")
        by_id[result_id] = {
            "score": score,
            "decision": decision,
            "justification": justification.strip(),
        }

    expected_ids = set(range(expected_count))
    if set(by_id) != expected_ids:
        missing = sorted(expected_ids - set(by_id))
        extra = sorted(set(by_id) - expected_ids)
        raise GeminiBatchValidationError(f"identifiants invalides: absents={missing}, extras={extra}")
    return [by_id[index] for index in range(expected_count)]


def _score_batch_once(batch: list[tuple[int, JobOffer]], model) -> None:
    """Score and atomically apply one complete structured Gemini batch."""
    text = _call_gemini_once(
        model,
        _build_batch_prompt(batch),
        max_tokens=max(1200, 180 * len(batch)),
        structured=True,
    )
    results = _parse_complete_batch(text, len(batch))
    # Apply only after the complete response has passed every validation.
    for (_, offer), result in zip(batch, results):
        _apply_llm_result(offer, result, "gemini")


def _fallback_batch(batch: list[tuple[int, JobOffer]], reason: str) -> None:
    for _, offer in batch:
        _score_with_secondary_or_heuristic(offer)
        if offer.scoring_method == "heuristic":
            offer.raison_score = f"{reason}: {offer.raison_score}"


def _score_batch_resilient(batch: list[tuple[int, JobOffer]], model) -> None:
    """Retry malformed output once, then split without ever calling per offer."""
    if not batch:
        return
    if model is None or _gemini_dead_for_session:
        _fallback_batch(batch, _gemini_unavailable_reason or "llm_unavailable")
        return

    last_error = None
    for attempt in (1, 2):
        try:
            _score_batch_once(batch, model)
            return
        except GeminiQuotaError as exc:
            _fallback_batch(batch, "gemini_quota_exhausted")
            return
        except Exception as exc:
            last_error = exc
            log.warning(
                f"Batch Gemini invalide/échoué ({len(batch)} offres), "
                f"tentative {attempt}/2: {type(exc).__name__}: {exc}"
            )

    if len(batch) >= MIN_GEMINI_BATCH_SIZE * 2:
        midpoint = len(batch) // 2
        log.warning(
            f"Découpage du batch Gemini de {len(batch)} offres en "
            f"{midpoint}+{len(batch) - midpoint}."
        )
        _score_batch_resilient(batch[:midpoint], model)
        _score_batch_resilient(batch[midpoint:], model)
        return

    _fallback_batch(
        batch,
        f"gemini_batch_invalid:{type(last_error).__name__ if last_error else 'unknown'}",
    )


def _score_batch(batch: list[tuple[int, JobOffer]], model) -> None:
    """Backward-compatible wrapper around resilient batch scoring."""
    _score_batch_resilient(batch, model)


def _iter_gemini_batches(offers: list[JobOffer]):
    """Yield batches up to BATCH_SIZE while avoiding a one-offer remainder."""
    start = 0
    total = len(offers)
    while start < total:
        size = min(BATCH_SIZE, total - start)
        if total - (start + size) == 1 and size > MIN_GEMINI_BATCH_SIZE:
            size -= 1
        end = start + size
        yield [(index, offers[index]) for index in range(start, end)]
        start = end


def _parse_date(date_str: str | None) -> datetime | None:
    """Try to parse a date string into a datetime. Handles common formats."""
    if not date_str:
        return None
    # Clean up the string
    date_str = date_str.strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(date_str, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _freshness_bonus(days_old: int) -> int:
    """Return a score bonus/penalty based on offer age in days.

    - 0-2 days:   +10 (just posted, apply fast)
    - 3-7 days:   +5  (still fresh)
    - 8-14 days:  +0  (neutral)
    - 15-21 days: -5  (getting stale)
    - 22+ days:   -10 (old, likely already filled)
    """
    if days_old <= 2:
        return 10
    elif days_old <= 7:
        return 5
    elif days_old <= 14:
        return 0
    elif days_old <= 21:
        return -5
    else:
        return -10


def _apply_freshness_bonus(offers: list[JobOffer]) -> None:
    """Apply freshness, without promoting heuristic/unscored offers."""
    now = datetime.now(timezone.utc)
    adjusted = 0

    for offer in offers:
        base_score = offer.score_gemini or 0
        parsed = _parse_date(offer.date_creation)

        if parsed:
            days_old = (now - parsed).days
            bonus = _freshness_bonus(days_old)
            offer.score_final = max(0, min(100, base_score + bonus))
            if bonus != 0:
                adjusted += 1
        else:
            offer.score_final = base_score

        if offer.scoring_method in {"gemini", "claude", "groq"}:
            offer.pertinent = offer.score_final >= config.SCORE_THRESHOLD
            offer.scoring_status = "accepted" if offer.pertinent else "rejected"
        else:
            # A local score is useful for diagnostics only. It can never make
            # an offer eligible for Notion insertion.
            offer.pertinent = False
            offer.scoring_status = "unscored"

    log.info(f"Fraîcheur: {adjusted} offres ajustées (bonus/malus appliqué)")


def score_offers(
    offers: list[JobOffer], diagnostics: dict | None = None
) -> list[JobOffer]:
    """Score in validated LLM batches; return only LLM-accepted offers."""
    global _gemini_dead_for_session, _gemini_unavailable_reason
    global _anthropic_dead_for_session
    # Session means one pipeline run, not the lifetime of a warm cloud process.
    _gemini_dead_for_session = False
    _gemini_unavailable_reason = None
    _anthropic_dead_for_session = False
    if not offers:
        return []

    # Pré-filtres durs (avant LLM, gratuit) — élimine 50-70% du bruit
    filtered = []
    counts = {"school": 0, "stage": 0, "title_not_ia": 0, "reject_kw": 0,
              "aggregator": 0, "too_short": 0, "too_old": 0}

    for offer in offers:
        title_norm = normalize_text(str(offer.titre or "")).lower()

        # Rejet absolu des contrats non-CDI
        contract_text = normalize_text(str(offer.type_contrat or "")).lower()
        description = str(offer.description or "")
        haystack_norm = (title_norm + " " + description[:500]).lower()
        forbidden_contract_words = [
            "alternance",
            "alternant",
            "apprentissage",
            "apprenti",
            "stage",
            "stagiaire",
            "internship",
            "professionnalisation",
        ]

        if any(word in title_norm or word in contract_text for word in forbidden_contract_words):
            offer.score_gemini = 0
            offer.pertinent = False
            offer.resume_gemini = "Offre non-CDI"
            offer.raison_score = "Éliminée : alternance, apprentissage ou stage"
            counts["stage"] += 1
            if diagnostics is not None:
                diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "non_cdi"
            continue

        # 0. HARD FILTER: require a software-development signal in the title.
        # A description can mention a technology incidentally in a sales role.
        if not _title_is_software(offer):
            from services.company_size_filter import _is_rd_whitelist
            if not _is_rd_whitelist(offer.entreprise or "", offer.description or ""):
                offer.score_gemini = 0
                offer.pertinent = False
                offer.resume_gemini = "Titre hors développement logiciel"
                offer.raison_score = f"Éliminée: titre '{offer.titre[:60]}' ne matche pas le scope"
                counts["title_not_ia"] += 1
                if diagnostics is not None:
                    diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "title_out_of_scope"
                continue

        # 1. Écoles / organismes formation
        if _is_school_offer(offer):
            offer.score_gemini = 0
            offer.pertinent = False
            offer.resume_gemini = "Offre publiée par une école/organisme de formation"
            offer.raison_score = f"Éliminée: {offer.entreprise} est une école"
            counts["school"] += 1
            if diagnostics is not None:
                diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "school"
            continue

        # 2. Stages (rejet absolu)
        if _is_stage_offer(offer):
            offer.score_gemini = 0
            offer.pertinent = False
            offer.resume_gemini = "Offre non-CDI"
            offer.raison_score = "Éliminée: stage, alternance ou apprentissage"
            counts["stage"] += 1
            if diagnostics is not None:
                diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "non_cdi"
            continue

        # 3. Reject keywords dans titre uniquement (pas dans description)
        # On n'utilise PAS la description ici car elle contient souvent des termes
        # comme "communication" ou "ressources" qui sont innocents dans une vraie offre IA.
        # Si le titre est déjà IA (whitelist matched plus haut), on a déjà gardé l'offre.
        # Donc ici on rejette UNIQUEMENT si le TITRE est clairement hors-scope.
        # NOTE : ce filtre devient moins critique car le filtre 0 (whitelist titre)
        # a déjà éliminé les hors-scope. Ce filtre 3 est une 2e sécurité.
        reject_hit = next((kw for kw in _REJECT_KW if kw in title_norm), None)
        if reject_hit and not _title_is_software(offer):
            offer.score_gemini = 5
            offer.pertinent = False
            offer.resume_gemini = f"Hors-scope ({reject_hit})"
            offer.raison_score = f"Éliminée: titre hors-scope sur '{reject_hit}'"
            counts["reject_kw"] += 1
            if diagnostics is not None:
                diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "out_of_scope"
            continue

        # 4. Aggregators with a vague description are low-value reposts.
        if _is_aggregator(offer) and not _title_is_software(offer) and _is_too_short_description(offer):
            offer.score_gemini = 10
            offer.pertinent = False
            offer.resume_gemini = f"Agrégateur ({offer.entreprise}) — desc courte"
            offer.raison_score = "Éliminée: agrégateur + desc < 200 chars"
            counts["aggregator"] += 1
            if diagnostics is not None:
                diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "aggregator"
            continue

        # 5. A short description is acceptable when the title is unambiguously software.
        if len((offer.description or "").strip()) < 100 and not _title_is_software(offer):
            offer.score_gemini = 10
            offer.pertinent = False
            offer.resume_gemini = "Description trop courte"
            offer.raison_score = "Éliminée: description < 100 chars + titre pas IA"
            counts["too_short"] += 1
            if diagnostics is not None:
                diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "description_too_short"
            continue

        # 6. Offre trop ancienne (config.MAX_OFFER_AGE_DAYS)
        # 60j premier scrape, 10j daily — voir config.py
        if _is_too_old(offer, max_days=config.MAX_OFFER_AGE_DAYS):
            offer.score_gemini = 5
            offer.pertinent = False
            offer.resume_gemini = f"Offre trop ancienne (>{config.MAX_OFFER_AGE_DAYS}j)"
            offer.raison_score = f"Éliminée: publiée il y a >{config.MAX_OFFER_AGE_DAYS}j"
            counts["too_old"] += 1
            if diagnostics is not None:
                diagnostics.setdefault("prefilter_by_offer", {})[id(offer)] = "too_old"
            continue

        filtered.append(offer)

    eliminated = sum(counts.values())
    if eliminated > 0:
        log.info(
            f"Pré-filtres (avant LLM) : {eliminated} éliminées "
            f"[{counts['title_not_ia']} titres hors-scope, {counts['school']} écoles, "
            f"{counts['stage']} stages, {counts['reject_kw']} hors-scope desc, "
            f"{counts['aggregator']} agrégateurs, {counts['too_short']} desc courtes, "
            f"{counts['too_old']} trop vieilles] → {len(filtered)} à scorer via LLM"
        )

    total = len(filtered)
    if diagnostics is not None:
        diagnostics["sent_to_scoring_ids"] = {id(o) for o in filtered}

    model = None
    try:
        model = _init_model() if total else None
    except Exception as exc:
        _gemini_unavailable_reason = f"gemini_not_configured:{type(exc).__name__}"
        log.warning(f"Gemini indisponible au démarrage du scoring: {exc}")

    for batch in _iter_gemini_batches(filtered):
        _score_batch_resilient(batch, model)
        log.info(f"Scoring traité: {batch[-1][0] + 1}/{total} offres")

    # Apply freshness bonus to compute score_final
    _apply_freshness_bonus(filtered)

    pertinent = [
        o for o in filtered
        if o.pertinent and o.scoring_method in {"gemini", "claude", "groq"}
    ]

    for offer in filtered:
        decision = {
            "accepted": "acceptée",
            "rejected": "rejetée",
            "unscored": "non scorée",
        }.get(offer.scoring_status or "", offer.scoring_status or "inconnue")
        score = offer.score_final if offer.score_final is not None else offer.score_gemini
        log.info(
            f"{offer.source} | {offer.entreprise} | {offer.titre} | "
            f"{score if score is not None else '-'} | "
            f"{offer.scoring_method or 'none'} | {decision}"
        )

    pertinent = sorted(
        pertinent,
        key=lambda o: (o.score_final or 0, o.score_gemini or 0),
        reverse=True,
    )
    if diagnostics is not None:
        diagnostics["scored_by_gemini_ids"] = {
            id(o) for o in filtered if o.scoring_method == "gemini"
        }
        diagnostics["scored_by_secondary_llm_ids"] = {
            id(o) for o in filtered if o.scoring_method in {"claude", "groq"}
        }
        diagnostics["scored_by_heuristic_ids"] = {
            id(o) for o in filtered if o.scoring_method == "heuristic"
        }
        diagnostics["unscored_ids"] = {
            id(o) for o in filtered if o.scoring_status == "unscored"
        }
        diagnostics["scoring_rejected_ids"] = {
            id(o) for o in filtered if o.scoring_status == "rejected"
        }
        diagnostics["scoring_accepted_ids"] = {id(o) for o in pertinent}
        diagnostics["pertinent_ids"] = {id(o) for o in pertinent}
        diagnostics["unscored_offers"] = [
            {
                "source": o.source,
                "entreprise": o.entreprise,
                "titre": o.titre,
                "url": o.url,
                "reason": o.raison_score,
            }
            for o in filtered if o.scoring_status == "unscored"
        ]
    gemini_count = sum(o.scoring_method == "gemini" for o in filtered)
    secondary_count = sum(o.scoring_method in {"claude", "groq"} for o in filtered)
    heuristic_count = sum(o.scoring_method == "heuristic" for o in filtered)
    unscored_count = sum(o.scoring_status == "unscored" for o in filtered)
    rejected_count = sum(o.scoring_status == "rejected" for o in filtered)
    log.info(
        "Scoring:\n"
        f"Gemini: {gemini_count}\n"
        f"LLM secondaire: {secondary_count}\n"
        f"Heuristique diagnostic: {heuristic_count}\n"
        f"Non scorées: {unscored_count}\n"
        f"Acceptées: {len(pertinent)}\n"
        f"Rejetées: {rejected_count}"
    )
    log.info(
        f"Tri par pertinence logicielle applique. Top 5 : "
        f"{[(o.titre[:40], o.score_final or o.score_gemini) for o in pertinent[:5]]}"
    )

    return pertinent


def audit_duplicates(offers: list[JobOffer]) -> list[JobOffer]:
    """Smart deduplication using Gemini to find semantic duplicates."""
    if len(offers) < 2:
        return offers
    if _gemini_dead_for_session:
        log.warning("Audit sémantique ignoré: Gemini est indisponible pour le reste du run.")
        return offers

    try:
        model = _init_model()
    except Exception as e:
        log.warning(f"Gemini Audit indisponible, déduplication sémantique ignorée: {e}")
        return offers
    # Prepare a compact list of offers for Gemini
    compact_list = []
    for i, o in enumerate(offers):
        compact_list.append(
            f"ID:{i} | {o.entreprise} | {o.titre} | {o.ville} | Résumé: {o.resume_gemini}"
        )

    user_prompt = "LISTE DES OFFRES À AUDITER :\n" + "\n".join(compact_list)
    # Scale max_output_tokens with offer count
    max_tokens = max(1000, min(4000, len(offers) * 20))

    try:
        text = _call_gemini_with_retry(
            model, AUDIT_PROMPT + "\n\n" + user_prompt, max_tokens=max_tokens
        )
        text = _clean_json_text(text)

        result = json.loads(text)
        groups = result.get("duplicate_groups", [])

        if not groups:
            log.info("Gemini Audit: Aucun doublon sémantique trouvé.")
            return offers

        # IDs to remove (keep only the first ID of each group)
        ids_to_remove = set()
        for group in groups:
            if not group or len(group) < 2:
                continue
            try:
                kept_id = int(group[0])
                if kept_id < 0 or kept_id >= len(offers):
                    continue
                for dupe_id in group[1:]:
                    val_id = int(dupe_id)
                    if val_id < 0 or val_id >= len(offers):
                        continue
                    ids_to_remove.add(val_id)
                    log.info(
                        f"Gemini Audit: Doublon détecté ! Fusion de '{offers[val_id].source}' vers '{offers[kept_id].source}' "
                        f"({offers[kept_id].entreprise} - {offers[kept_id].titre})"
                    )
            except ValueError:
                continue

        filtered_offers = [
            offers[i] for i in range(len(offers)) if i not in ids_to_remove
        ]
        log.info(
            f"Gemini Audit: {len(ids_to_remove)} doublons sémantiques supprimés. "
            f"Restant: {len(filtered_offers)}"
        )
        return filtered_offers

    except Exception as e:
        log.warning(f"Gemini Audit failed: {e}")
        return offers
