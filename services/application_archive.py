"""
Archivage automatique des candidatures envoyées.

Structure : `applied/YYYY-MM-DD/{Entreprise sanitisée}/`
  ├── CV.pdf                  (copie du CV envoyé — ATS ou visuel)
  ├── LDM.pdf                 (copie de la LDM envoyée si applicable)
  ├── LDM.txt                 (version texte de la LDM)
  └── info.md                 (URL, poste, ville, source, ATS, page_id Notion, etc.)

Why this exists:
  Le dossier CONFIRMED/ existait mais n'était pas alimenté automatiquement.
  Conséquence : impossible de retrouver le CV/LDM exact envoyés à une boîte
  qui répond positivement 3 semaines plus tard.

  Ce module est appelé par tous les scripts apply_* JUSTE avant le clic submit final
  (ou juste après confirmation succès), pour garantir 100% de traçabilité.

Usage:
    from services.application_archive import archive_application
    archive_path = archive_application(
        entreprise="Thales",
        poste="Ingénieur IA",
        url="https://...",
        cv_path="Bot/CV_Candidat_ATS.pdf",
        ldm_pdf_path=".playwright-cli-claude/LDM.pdf",
        ldm_text_path=".playwright-cli-claude/ldm_text.txt",
        notion_page_id="abc-123",
        source="hellowork",
        ats="workday",
        ville="Cannes",
    )
    # archive_path = "applied/2026-05-21/Thales/"
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import shutil
from pathlib import Path
from typing import Optional


_ROOT = Path(os.environ.get("APPLIED_ROOT", "applied"))


def _sanitize_dirname(name: str, max_len: int = 80) -> str:
    """Make a string safe for use as a directory name on Windows + Linux.

    Strips characters Windows forbids (<>:"|?*) and trailing dots/spaces.
    """
    if not name:
        return "Entreprise_non_precisee"
    # Replace forbidden Windows chars
    cleaned = re.sub(r'[<>:"|?*\\/]', "_", name)
    # Collapse whitespace/dots
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    # Trim
    cleaned = cleaned[:max_len].strip(" .")
    return cleaned or "Entreprise_non_precisee"


def archive_path_for(entreprise: str, applied_at: Optional[_dt.datetime] = None) -> Path:
    """Return the canonical archive path for an entreprise + date.

    If a folder already exists for this entreprise today (collision: 2 offres
    same day same company), append a numeric suffix.
    """
    dt = applied_at or _dt.datetime.now()
    day = dt.strftime("%Y-%m-%d")
    base = _ROOT / day / _sanitize_dirname(entreprise)
    if not base.exists():
        return base
    # Collision: try -2, -3, ...
    n = 2
    while True:
        cand = _ROOT / day / f"{_sanitize_dirname(entreprise)}-{n}"
        if not cand.exists():
            return cand
        n += 1


def archive_application(
    *,
    entreprise: str,
    poste: str = "",
    url: str = "",
    ville: str = "",
    cv_path: Optional[str] = None,
    ldm_pdf_path: Optional[str] = None,
    ldm_text_path: Optional[str] = None,
    notion_page_id: str = "",
    source: str = "",
    ats: str = "",
    application_id: str = "",
    extra_files: Optional[list[str]] = None,
    extra_info: Optional[dict] = None,
) -> Path:
    """Create the archive folder and copy all relevant files into it.

    Returns the Path to the created folder. Creates parents as needed.
    Safe to call before final submit — info.md will note the timestamp.
    """
    folder = archive_path_for(entreprise)
    folder.mkdir(parents=True, exist_ok=True)

    # Copy CV with original filename if recognizable, else CV.pdf
    if cv_path and os.path.isfile(cv_path):
        cv_dest_name = "CV.pdf"
        try:
            src_basename = os.path.basename(cv_path)
            if src_basename.lower().endswith(".pdf"):
                cv_dest_name = src_basename
        except Exception:
            pass
        shutil.copy2(cv_path, folder / cv_dest_name)

    # Copy LDM PDF
    if ldm_pdf_path and os.path.isfile(ldm_pdf_path):
        ldm_dest = "LDM.pdf"
        try:
            src_basename = os.path.basename(ldm_pdf_path)
            if src_basename.lower().endswith(".pdf"):
                ldm_dest = src_basename
        except Exception:
            pass
        shutil.copy2(ldm_pdf_path, folder / ldm_dest)

    # Copy LDM text (for grepping later)
    if ldm_text_path and os.path.isfile(ldm_text_path):
        shutil.copy2(ldm_text_path, folder / "LDM.txt")

    # Copy any extra files (plaquette, attestations, etc.)
    if extra_files:
        for fp in extra_files:
            if fp and os.path.isfile(fp):
                shutil.copy2(fp, folder / os.path.basename(fp))

    # Write info.md
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    info_lines = [
        f"# {entreprise} — {poste or '(poste non précisé)'}",
        "",
        f"- **Date** : {now}",
        f"- **Ville** : {ville or '(non précisée)'}",
        f"- **URL** : {url or '(non précisée)'}",
        f"- **Source** : {source or '(non précisée)'}",
        f"- **ATS** : {ats or '(non précisé)'}",
    ]
    if notion_page_id:
        info_lines.append(f"- **Notion page_id** : {notion_page_id}")
    if application_id:
        info_lines.append(f"- **Application ID** : {application_id}")
    if extra_info:
        info_lines.append("")
        info_lines.append("## Notes complémentaires")
        for k, v in extra_info.items():
            info_lines.append(f"- **{k}** : {v}")
    (folder / "info.md").write_text("\n".join(info_lines) + "\n", encoding="utf-8")

    return folder


def find_archive(entreprise: str, *, on_date: Optional[_dt.date] = None) -> Optional[Path]:
    """Look up an archive folder for a given entreprise (and optionally a specific date)."""
    if on_date:
        day = on_date.strftime("%Y-%m-%d")
        cand = _ROOT / day / _sanitize_dirname(entreprise)
        return cand if cand.exists() else None
    if not _ROOT.exists():
        return None
    # Search all date folders
    target = _sanitize_dirname(entreprise)
    matches: list[Path] = []
    for day_dir in sorted(_ROOT.iterdir(), reverse=True):
        if not day_dir.is_dir():
            continue
        for ent_dir in day_dir.iterdir():
            if ent_dir.is_dir() and ent_dir.name.startswith(target):
                matches.append(ent_dir)
    return matches[0] if matches else None


def list_today() -> list[Path]:
    """Return all archive folders created today."""
    day = _dt.datetime.now().strftime("%Y-%m-%d")
    day_dir = _ROOT / day
    if not day_dir.exists():
        return []
    return [p for p in day_dir.iterdir() if p.is_dir()]
