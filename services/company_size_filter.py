"""
Filtre des offres selon la taille de l'entreprise.

Politique (décidée 2026-05-21) : viser UNIQUEMENT 1000-2000 employés.
  - Grandes boîtes (5000+) → pistonnage, RH formalistes, chances faibles
  - Petites boîtes (<500) → souvent sans pipeline IA mature, moins formateur
  - Cible idéale : ETI 1000-2000 employés (= 800-2400 avec tolérance ±20%)

Sources d'information sur l'effectif (par ordre de préférence) :
  1. Champ "Effectif" extrait par Gemini scoring (à ajouter)
  2. API Pappers (gratuit, requiert clé) — TODO
  3. Heuristique : nom d'entreprise → liste blanche/noire connue
  4. Description de l'offre : keywords (e.g. "groupe de 50 000 collaborateurs")

Comportement :
  - filter_offers_by_size(offers) → garde uniquement les ETI cibles
  - Les offres rejetées sont loggées dans `.apply-state/size_skipped.csv`
"""

from __future__ import annotations

import csv
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from utils.logger import get_logger

log = get_logger(__name__)


# Cible : 1000-2000 employés, tolérance ±20%
SIZE_MIN = int(os.environ.get("COMPANY_SIZE_MIN", "800"))
SIZE_MAX = int(os.environ.get("COMPANY_SIZE_MAX", "2400"))
ENABLE_FILTER = os.environ.get("COMPANY_SIZE_FILTER", "1") not in {"0", "false", "False"}

_SKIP_LOG = Path(os.environ.get("SIZE_SKIPPED_LOG", ".apply-state/size_skipped.csv"))


# ─── Listes statiques connues (curated) ───────────────────────────────────────

# Grandes entreprises (>2400 employés) à exclure absolument
KNOWN_LARGE = {
    "thales", "thales alenia space", "thales group", "thales sa",
    "airbus", "airbus defence", "airbus helicopters", "airbus group",
    "safran", "safran electronics", "safran aircraft", "safran helicopter",
    "dassault", "dassault aviation", "dassault systèmes", "dassault systemes",
    "naval group", "mbda", "ariane", "ariane group", "arianegroup",
    "edf", "engie", "totalenergies", "total", "veolia", "suez", "orano",
    "renault", "stellantis", "psa", "peugeot", "citroen", "michelin",
    "alstom", "bombardier",
    "atos", "capgemini", "sopra", "sopra steria", "cgi", "accenture", "ibm",
    "orange", "bouygues", "bouygues telecom", "bouygues energies", "sfr", "free", "altice",
    "sncf", "ratp", "vinci", "vinci construction", "vinci energies", "vinci immobilier",
    "eiffage", "spie", "colas",
    "loreal", "l'oréal", "lvmh", "kering", "hermes", "hermès", "chanel",
    "danone", "carrefour", "auchan", "leclerc", "intermarché", "casino",
    "société générale", "societe generale", "bnp", "bnp paribas", "crédit agricole",
    "credit agricole", "crédit mutuel", "credit mutuel", "lcl", "axa", "allianz",
    "groupama", "macif", "maif", "covea", "natixis", "bpce", "banque populaire",
    "caisse d'épargne", "caisse depargne",
    "inserm", "cnrs", "cea", "onera", "inria",
    "google", "amazon", "microsoft", "meta", "facebook", "apple", "netflix",
    "salesforce", "oracle", "sap", "vmware",
    # Pharma (ajouts 2026-05-23)
    "sanofi", "servier", "ipsen", "pierre fabre", "boehringer",
    "biomérieux", "biomerieux", "biomérieux sa", "novartis france",
    "pfizer france", "roche france", "merck france", "abbvie", "astrazeneca",
    "lvmh recherche", "l'oréal recherche",
    # Tech / Banque / Assurance / Telco supplémentaires
    "nespresso", "nestlé", "nestle", "nestlé france",
    "malakoff humanis", "ag2r", "ag2r la mondiale",
    "cnp assurances", "abeille assurances", "aéma", "aema",
    "direct assurance", "generali", "generali france",
    "la poste", "la banque postale", "geopost", "chronopost",
    "tk elevator", "schneider electric", "alten", "altran", "akkodis", "expleo",
    "edf renewables", "engie solutions", "engie cofely",
    "airbus innovations", "thales research", "safran tech",
    "framatome", "areva", "edf renouvelables",
    "renault group", "stellantis france", "valeo",
    "carrefour group", "carrefour france",
    "decathlon",
    "saint-gobain", "saint gobain",
    "veolia france", "suez france",
}

# Petites structures à exclure des résultats — par exemple vos propres
# entreprises / side-projects, pour ne pas vous proposer vos propres offres.
# Noms en minuscules. Exemple :
KNOWN_SMALL = {
    # "ma-startup", "mon-asso",
}

# Whitelist R&D top tier — on garde même si trop grand (recherche IA réelle, alternance intéressante)
RD_WHITELIST = {
    "inria", "cnrs", "inserm", "cea", "onera", "ifremer", "irsn",
    "inrae", "irstea", "ines", "ipsl", "cnes",
    "sanofi r&d", "sanofi recherche", "total r&d", "totalenergies r&d",
    "thales research", "airbus innovations", "safran tech",
    "renault group r&d", "michelin r&d",
    "société générale digital factory", "bnp paribas data factory",
    "ai/r&d", "research & development",
}


def _is_rd_whitelist(entreprise: str, description: str = "") -> bool:
    """Bypass company size filter for R&D / recherche pure."""
    ent = (entreprise or "").lower()
    for kw in RD_WHITELIST:
        if kw in ent:
            return True
    # Détecte mention "R&D" / "recherche" dans description avec un labo lié
    desc_low = (description or "").lower()[:1500]
    if ("centre de recherche" in desc_low or "laboratoire de recherche" in desc_low) and \
       ("intelligence artificielle" in desc_low or "machine learning" in desc_low):
        return True
    return False


def _extract_size_from_text(text: str) -> Optional[int]:
    """Try to extract an employee count from offer description / company info.

    Looks for patterns like:
      - "X 000 collaborateurs", "X 000 employés", "X 000 salariés"
      - "X 000 personnes"
      - "groupe de X"
      - "compte X 000"
      - "effectif de X"
    Returns the largest matching number found, or None.
    """
    if not text:
        return None
    t = text.lower()

    patterns = [
        r"(\d[\d\s.,]{0,8})\s*(?:000\s*)?(?:collaborateurs|salari[ée]s|employ[ée]s|personnes)",
        r"groupe\s+de\s+(\d[\d\s.,]{0,8})",
        r"compte\s+(?:près\s+de\s+)?(\d[\d\s.,]{0,8})",
        r"effectif\s+(?:de\s+)?(\d[\d\s.,]{0,8})",
    ]

    found_values: list[int] = []
    for pat in patterns:
        for m in re.finditer(pat, t):
            raw = m.group(1).replace(" ", "").replace(",", "").replace(".", "")
            try:
                n = int(raw)
                # If the original pattern said "X 000" (thousand), multiply
                if "000" in m.group(0).replace(raw, "", 1):
                    n = n * 1000
                if 5 < n < 1_000_000:  # sanity bounds
                    found_values.append(n)
            except ValueError:
                continue

    if not found_values:
        return None
    return max(found_values)


def estimate_company_size(entreprise: str, description: str = "") -> tuple[Optional[int], str]:
    """Estimate company size. Returns (size, reason).

    size can be None (unknown). reason is a short tag for logging.
    """
    if not entreprise:
        return None, "no_company"

    ent_norm = entreprise.strip().lower()

    # Strict known-large match (substring)
    for big in KNOWN_LARGE:
        if big in ent_norm:
            return 50_000, f"known_large:{big}"

    for tiny in KNOWN_SMALL:
        if tiny in ent_norm:
            return 10, f"known_small:{tiny}"

    # Try text extraction from description
    n = _extract_size_from_text(description)
    if n is not None:
        return n, "text_extract"

    return None, "unknown"


def is_target_size(size: Optional[int]) -> bool:
    """Check if a company size is within the target range."""
    if size is None:
        # Unknown size: let it through (don't filter out potentially good fits)
        return True
    return SIZE_MIN <= size <= SIZE_MAX


def _log_skip(entreprise: str, poste: str, url: str, size: Optional[int], reason: str) -> None:
    _SKIP_LOG.parent.mkdir(parents=True, exist_ok=True)
    new_file = not _SKIP_LOG.exists()
    with _SKIP_LOG.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["timestamp", "entreprise", "poste", "url", "estimated_size", "reason"])
        w.writerow([
            datetime.now().isoformat(timespec="seconds"),
            entreprise, poste, url, size or "", reason,
        ])


def filter_offers_by_size(offers: list) -> list:
    """Drop offers whose company is outside the target size range. Logs skips."""
    if not ENABLE_FILTER:
        log.info("[SIZE] Filter disabled (COMPANY_SIZE_FILTER=0)")
        return offers

    kept = []
    skipped = 0
    rd_kept = 0
    for o in offers:
        ent = getattr(o, "entreprise", "") or ""
        desc = getattr(o, "description", "") or ""
        poste = getattr(o, "titre", "") or ""
        url = getattr(o, "url", "") or ""

        # R&D whitelist : bypass total
        if _is_rd_whitelist(ent, desc):
            kept.append(o)
            rd_kept += 1
            continue

        size, reason = estimate_company_size(ent, desc)
        if is_target_size(size):
            kept.append(o)
        else:
            skipped += 1
            _log_skip(ent, poste, url, size, reason)

    log.info(
        f"[SIZE] {len(kept)} offres conservées ({rd_kept} R&D whitelist), {skipped} skip "
        f"(cible {SIZE_MIN}-{SIZE_MAX} employés)"
    )
    return kept
