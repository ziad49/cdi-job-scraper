"""Politique d'apply unifiée — basée sur le repo de Gael (2026-05-25).

Régles strictes pour éviter de s'enliser sur les patterns bloquants :
- MAX 2 tentatives sur un pattern inconnu
- Au 2ème échec → SKIP et passe à l'offre suivante (status "Plus dispo" ou "Impossible")
- Pas de bypass anti-bot (Patchright NE déboque PAS SmartRecruiters)
- SmartRecruiters / Workday combobox = PAUSE manuelle assumée
"""
from __future__ import annotations

import enum
from dataclasses import dataclass

MAX_APPLY_ATTEMPTS = 2
MAX_RUNCODE_PER_OFFER = 1  # un seul run-code d'investigation par offre


class ATSType(str, enum.Enum):
    """Types d'ATS reconnus."""
    HW_NATIVE       = "hellowork-native"
    LEVER           = "lever"
    LUMESSE         = "lumesse"
    ADEQUASYS       = "adequasys"
    SOFTY           = "softy"
    APEC_INTERNAL   = "apec-internal"
    APEC_EXTERNAL   = "apec-external"
    WTTJ_NATIVE     = "wttj-native"
    SMARTRECRUITERS = "smartrecruiters"
    WORKDAY         = "workday"
    SUCCESSFACTORS  = "successfactors"
    TALENT_SOFT     = "talent-soft"
    ICIMS           = "icims"
    ALTAYS          = "altays"
    ORACLE_HCM      = "oracle-hcm"
    PASS_GOUV       = "pass-gouv"
    ENGAGEMENT_JEUNES = "engagement-jeunes"
    UNKNOWN         = "unknown"


@dataclass
class ATSPolicy:
    """Politique par ATS."""
    name: str
    auto_friendly: bool       # True si auto-fillable sans assistance
    requires_account: bool    # True si compte requis (state-save needed)
    requires_human_captcha: bool  # True si captcha manuel obligatoire
    skip_immediately: bool    # True = ne pas tenter d'apply
    notes: str = ""


# Politiques basées sur l'analyse 2026-05-24
ATS_POLICIES: dict[ATSType, ATSPolicy] = {
    ATSType.HW_NATIVE: ATSPolicy(
        name="HelloWork natif",
        auto_friendly=True, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="Pattern bounce/cv?origin=ResponseOffer = success. Click BUTTON 'Postuler sur le site du recruteur' en bas de page.",
    ),
    ATSType.LEVER: ATSPolicy(
        name="Lever.co",
        auto_friendly=True, requires_account=False, requires_human_captcha=False, skip_immediately=False,
        notes="Form ultra-simple. setInputFiles #resume-upload-input. Location: keyboard.type + ArrowDown + Enter.",
    ),
    ATSType.LUMESSE: ATSPolicy(
        name="Lumesse (recruitmentplatform.com)",
        auto_friendly=False, requires_account=False, requires_human_captcha=False, skip_immediately=False,
        notes="CV import auto-fills basics. ~17 selects custom à remplir manuel. Postuler manuellement.",
    ),
    ATSType.ADEQUASYS: ATSPolicy(
        name="Adequasys",
        auto_friendly=True, requires_account=False, requires_human_captcha=True, skip_immediately=False,
        notes="Form natif 5 étapes. MUI Select pour TITRE. CAPTCHA image lisible par Claude Vision (3 retries OK).",
    ),
    ATSType.SOFTY: ATSPolicy(
        name="Softy.pro",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="Création compte avec autocomplete Google Places adresse. Préfére state-load session pré-loggée.",
    ),
    ATSType.APEC_INTERNAL: ATSPolicy(
        name="Apec interne",
        auto_friendly=True, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="Bouton 'Postuler' simple (sans 'site du partenaire/entreprise'). URL success: promotion-de-service.html?idCandidature=",
    ),
    ATSType.APEC_EXTERNAL: ATSPolicy(
        name="Apec externe",
        auto_friendly=False, requires_account=False, requires_human_captcha=False, skip_immediately=True,
        notes="'Postuler sur le site du partenaire/entreprise' → redirect vers Engagement Jeunes/Altays/iCIMS/etc. Skip.",
    ),
    ATSType.WTTJ_NATIVE: ATSPolicy(
        name="WTTJ natif",
        auto_friendly=True, requires_account=False, requires_human_captcha=False, skip_immediately=False,
        notes="Form WTTJ intégré. LDM = textarea.",
    ),
    ATSType.SMARTRECRUITERS: ATSPolicy(
        name="SmartRecruiters",
        auto_friendly=False, requires_account=False, requires_human_captcha=True, skip_immediately=False,
        notes="Form gated par Fingerprint.js anti-bot. Patchright NE DEBLOQUE PAS. PAUSE captcha manuel: remplir form + signaler user + attendre confirmation.",
    ),
    ATSType.WORKDAY: ATSPolicy(
        name="Workday",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="CV upload OK via autofillWithResume. Comboboxes Pays/Indicatif/Diplôme refusent clics auto → PAUSE user pour clic manuel après 2 essais max.",
    ),
    ATSType.SUCCESSFACTORS: ATSPolicy(
        name="SuccessFactors",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="#privacy-overlay bloque clicks → document.getElementById('privacy-overlay')?.remove(). OTP IMAP via helpers.py otp.",
    ),
    ATSType.TALENT_SOFT: ATSPolicy(
        name="Talent-Soft Cegid",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=True,
        notes="Compte par tenant — chaque client Talent-Soft = compte séparé. Skip sauf si compte pré-créé.",
    ),
    ATSType.ICIMS: ATSPolicy(
        name="iCIMS",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="ATS standard. Compte iCIMS partagé par certains recruteurs.",
    ),
    ATSType.ALTAYS: ATSPolicy(
        name="Altays (clicnjob)",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="iframe embedded sur SNCF/etc. Navigate directly to altays-progiciels.com URL via tab-new.",
    ),
    ATSType.ORACLE_HCM: ATSPolicy(
        name="Oracle HCM Cloud",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=False,
        notes="Heavy SPA. Inactivity modal 'Êtes-vous toujours avec nous?'. Cookie banner overlay. Browser-Use vision-based préféré.",
    ),
    ATSType.PASS_GOUV: ATSPolicy(
        name="Pass Fonction Publique",
        auto_friendly=False, requires_account=True, requires_human_captcha=False, skip_immediately=True,
        notes="Compte fonction publique requis. Skip.",
    ),
    ATSType.ENGAGEMENT_JEUNES: ATSPolicy(
        name="Engagement Jeunes (agrégateur)",
        auto_friendly=False, requires_account=False, requires_human_captcha=False, skip_immediately=True,
        notes="Agrégateur Apec qui redirige vers ATS recruteur. Pattern complexe (souvent Altays/SuccessFactors). Skip.",
    ),
    ATSType.UNKNOWN: ATSPolicy(
        name="Inconnu",
        auto_friendly=False, requires_account=False, requires_human_captcha=False, skip_immediately=False,
        notes="Inspecter manuellement.",
    ),
}


# URL → ATSType mapping
_URL_PATTERNS: list[tuple[str, ATSType]] = [
    ("smartrecruiters.com",           ATSType.SMARTRECRUITERS),
    ("myworkdayjobs.com",             ATSType.WORKDAY),
    ("workday",                       ATSType.WORKDAY),
    ("successfactors.eu",             ATSType.SUCCESSFACTORS),
    ("sfsf.",                         ATSType.SUCCESSFACTORS),
    ("recruitmentplatform.com",       ATSType.LUMESSE),
    ("talent-soft.com",               ATSType.TALENT_SOFT),
    ("talentsoft",                    ATSType.TALENT_SOFT),
    ("icims.com",                     ATSType.ICIMS),
    ("softy.pro",                     ATSType.SOFTY),
    ("adequasys.com",                 ATSType.ADEQUASYS),
    ("altays-progiciels.com",         ATSType.ALTAYS),
    ("clicnjob",                      ATSType.ALTAYS),
    ("oraclecloud.com",               ATSType.ORACLE_HCM),
    ("/CX_1001/",                     ATSType.ORACLE_HCM),
    ("lever.co",                      ATSType.LEVER),
    ("engagement-jeunes.com",         ATSType.ENGAGEMENT_JEUNES),
    ("pass.fonction-publique.gouv",   ATSType.PASS_GOUV),
    ("hellowork.com/fr-fr/bounce",    ATSType.HW_NATIVE),
    ("hellowork.com",                 ATSType.HW_NATIVE),
    ("welcometothejungle.com",        ATSType.WTTJ_NATIVE),
    ("apec.fr/candidat",              ATSType.APEC_INTERNAL),
]


def detect_ats(url: str) -> ATSType:
    """Détecte le type d'ATS depuis l'URL. Retourne UNKNOWN si pas de match."""
    if not url:
        return ATSType.UNKNOWN
    low = url.lower()
    for pattern, ats in _URL_PATTERNS:
        if pattern in low:
            return ats
    return ATSType.UNKNOWN


def get_policy(ats: ATSType) -> ATSPolicy:
    """Retourne la politique pour un ATS."""
    return ATS_POLICIES.get(ats, ATS_POLICIES[ATSType.UNKNOWN])


def should_skip(url: str) -> tuple[bool, str]:
    """True si on doit skip cette offre d'office (pas auto-friendly + skip_immediately)."""
    ats = detect_ats(url)
    policy = get_policy(ats)
    if policy.skip_immediately:
        return True, f"skip:{ats.value}:{policy.notes[:50]}"
    return False, ats.value
