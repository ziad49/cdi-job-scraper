from dataclasses import dataclass
from typing import Optional
from utils.string_utils import normalize_company, normalize_title, normalize_text


@dataclass
class JobOffer:
    titre: str
    entreprise: str
    description: str
    ville: str
    url: str
    type_contrat: str  # "Alternance", "Contrat d'apprentissage", "Contrat de professionnalisation"
    source: str  # "france_travail", "wttj", "indeed", "labonnealternance", "hellowork"
    contact: Optional[str] = None
    date_debut: Optional[str] = None  # Date de début du contrat
    duree: Optional[str] = None  # Durée du contrat (ex: "12 Mois")
    date_creation: Optional[str] = None  # Date de publication de l'offre
    score_gemini: Optional[int] = None
    score_final: Optional[int] = None  # score_gemini + freshness bonus
    resume_gemini: Optional[str] = None
    raison_score: Optional[str] = None
    pertinent: Optional[bool] = None
    # Provenance and eligibility are separate from the numeric diagnostic score.
    # Only successful LLM scoring may set an offer to "accepted".
    scoring_method: Optional[str] = None
    scoring_status: Optional[str] = None  # accepted | rejected | unscored

    def dedup_key_url(self) -> str:
        return self.url.strip().rstrip("/").lower()

    def dedup_key_combo(self) -> str:
        # Use smarter normalization for better matching
        norm_ent = normalize_company(self.entreprise)
        norm_titre = normalize_title(self.titre)
        norm_ville = normalize_text(self.ville)
        return f"{norm_ent}|{norm_titre}|{norm_ville}"
