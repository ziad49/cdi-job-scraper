"""
Anti-doublon : tracker SQLite des candidatures déjà envoyées.

Why this exists:
  Notion peut désynchroniser, perdre un statut, ou ne pas avoir l'offre
  dupliquée si elle vient d'une autre source. Ce module garde une trace
  locale persistante hashée (URL + entreprise) pour bloquer tout repostulage.

Decision policy:
  - Hash = sha256(normalize_url(url) + "|" + normalize_company(entreprise))
  - Stocké dans la même DB SQLite que offer_cache (`.apply-state/offers.db`)
  - mark_applied() à appeler après chaque submit réussi
  - is_applied() à appeler au scraping AVANT insertion Notion
  - is_applied() à appeler au claim AVANT de réserver une offre
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from pathlib import Path
from typing import Optional

from utils.string_utils import normalize_company, normalize_title, normalize_text

_DB_PATH = Path(os.environ.get("OFFER_CACHE_DB", ".apply-state/offers.db"))


def _normalize_url(url: str) -> str:
    """Normalize URL for stable hash. Strips trailing slashes, query strings
    that change between visits (utm_*, gclid, etc.), and lowercases the domain."""
    if not url:
        return ""
    u = url.strip().rstrip("/").lower()
    # Strip query parts that don't identify the offer
    if "?" in u:
        base, query = u.split("?", 1)
        kept = []
        for part in query.split("&"):
            if not part:
                continue
            key = part.split("=", 1)[0]
            # Keep meaningful identifiers (job ids, refs), strip tracking
            if key.startswith(("utm_", "gclid", "fbclid", "source", "ref_", "campaign")):
                continue
            kept.append(part)
        u = base + ("?" + "&".join(sorted(kept)) if kept else "")
    return u


def _hash(url: str, entreprise: str) -> str:
    norm_url = _normalize_url(url)
    norm_ent = normalize_company(entreprise or "")
    key = f"{norm_url}|{norm_ent}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS applications (
            hash         TEXT PRIMARY KEY,
            url          TEXT NOT NULL,
            entreprise   TEXT NOT NULL,
            poste        TEXT,
            ville        TEXT,
            source       TEXT,
            page_id      TEXT,
            archive_path TEXT,
            applied_at   REAL NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_apps_url ON applications(url)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_apps_entreprise ON applications(entreprise)")
    conn.commit()
    return conn


def is_applied(url: str, entreprise: str) -> bool:
    """Return True if (url, entreprise) has already been submitted."""
    h = _hash(url, entreprise)
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM applications WHERE hash = ? LIMIT 1", (h,)
        ).fetchone()
    return row is not None


# Default cooldown : ne pas re-postuler à la même entreprise+poste dans cette fenêtre
DEFAULT_COOLDOWN_DAYS = int(os.environ.get("APPLY_COOLDOWN_DAYS", "30"))


def is_applied_recently(url: str, entreprise: str, poste: str = "", ville: str = "",
                        cooldown_days: int = DEFAULT_COOLDOWN_DAYS) -> Optional[dict]:
    """Return record if (entreprise + poste + ville) has been applied to within cooldown_days.

    Plus large que is_applied() : matche aussi sur (entreprise+titre+ville) normalisés
    pour catcher les offres repostées par un autre site avec une URL différente.
    Et applique un cooldown temporel : si la candidature est plus ancienne que
    cooldown_days, on autorise une nouvelle (au cas où l'offre est re-postée).
    """
    norm_ent = normalize_company(entreprise or "")
    norm_titre = normalize_title(poste or "")
    norm_ville = normalize_text(ville or "")
    cutoff = time.time() - cooldown_days * 86400

    with _conn() as conn:
        # 1) Match URL exact + entreprise (le hash existant)
        h = _hash(url, entreprise)
        row = conn.execute(
            "SELECT url, entreprise, poste, ville, applied_at FROM applications "
            "WHERE hash = ? AND applied_at > ? LIMIT 1",
            (h, cutoff),
        ).fetchone()
        if row:
            return {"url": row[0], "entreprise": row[1], "poste": row[2],
                    "ville": row[3], "applied_at": row[4], "reason": "url+entreprise match"}

        # 2) Match (entreprise + poste + ville) normalisés dans la fenêtre cooldown
        if norm_ent:
            rows = conn.execute(
                "SELECT url, entreprise, poste, ville, applied_at FROM applications "
                "WHERE applied_at > ?",
                (cutoff,),
            ).fetchall()
            for r in rows:
                r_ent = normalize_company(r[1] or "")
                r_titre = normalize_title(r[2] or "")
                r_ville = normalize_text(r[3] or "")
                if r_ent == norm_ent and r_titre == norm_titre and r_ville == norm_ville:
                    return {"url": r[0], "entreprise": r[1], "poste": r[2],
                            "ville": r[3], "applied_at": r[4],
                            "reason": "entreprise+poste+ville match (URL différente)"}
    return None


def get_applied(url: str, entreprise: str) -> Optional[dict]:
    """Return full record if applied, else None."""
    h = _hash(url, entreprise)
    with _conn() as conn:
        row = conn.execute(
            "SELECT url, entreprise, poste, ville, source, page_id, archive_path, applied_at "
            "FROM applications WHERE hash = ?",
            (h,),
        ).fetchone()
    if not row:
        return None
    return {
        "url": row[0],
        "entreprise": row[1],
        "poste": row[2],
        "ville": row[3],
        "source": row[4],
        "page_id": row[5],
        "archive_path": row[6],
        "applied_at": row[7],
    }


def mark_applied(
    *,
    url: str,
    entreprise: str,
    poste: str = "",
    ville: str = "",
    source: str = "",
    page_id: str = "",
    archive_path: str = "",
) -> str:
    """Record a successful application. Returns the legacy hash.

    Backward-compat shim: writes to the legacy `applications` table AND
    forwards to `services.submissions.mark_confirmed` so the new source of
    truth stays consistent regardless of how the caller is structured.
    Idempotent — relancer ne duplique pas.

    If page_id is empty (legacy scrapers), we synthesize a stable
    'legacy-<sha1[:24]>' id from URL+entreprise so the submissions ledger has
    a key. Same algorithm as migrate_from_applied_tracker → no duplicates on
    cross-write.
    """
    h = _hash(url, entreprise)
    with _conn() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO applications
               (hash, url, entreprise, poste, ville, source, page_id, archive_path, applied_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (h, url, entreprise, poste, ville, source, page_id, archive_path, time.time()),
        )
    try:
        import hashlib as _hl
        from services.submissions import mark_confirmed
        sub_page_id = page_id or "legacy-" + _hl.sha1(
            f"{(url or '').strip().lower().rstrip('/')}|{(entreprise or '').strip().lower()}"
            .encode()
        ).hexdigest()[:24]
        mark_confirmed(
            page_id=sub_page_id,
            agent=source,  # legacy: stored the offer source, not the agent
            entreprise=entreprise,
            poste=poste,
            url=url,
        )
    except Exception:
        # Never let the new ledger fail the legacy path.
        pass
    return h


def unmark_applied(url: str, entreprise: str) -> bool:
    """Remove a record (e.g. submission was actually rejected by ATS). Returns True if removed."""
    h = _hash(url, entreprise)
    with _conn() as conn:
        cur = conn.execute("DELETE FROM applications WHERE hash = ?", (h,))
        return cur.rowcount > 0


def list_recent(limit: int = 50) -> list[dict]:
    """Return last N applications, newest first."""
    with _conn() as conn:
        rows = conn.execute(
            """SELECT url, entreprise, poste, ville, source, page_id, archive_path, applied_at
               FROM applications ORDER BY applied_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [
        {
            "url": r[0], "entreprise": r[1], "poste": r[2], "ville": r[3],
            "source": r[4], "page_id": r[5], "archive_path": r[6], "applied_at": r[7],
        }
        for r in rows
    ]


def stats() -> dict:
    with _conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        last_7d = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE applied_at > ?",
            (time.time() - 7 * 86400,),
        ).fetchone()[0]
    return {"total": total, "last_7_days": last_7d}


def get_applied_count(*, since_days: int | None = None, agent: str | None = None) -> int:
    """Legacy counter API — désormais un thin wrapper sur services.submissions.

    Pourquoi : depuis la refonte du compteur, la source de vérité est la table
    `submissions` (alimentée par la barrière, source inratable). Cette fonction
    reste exposée pour compatibilité avec tout caller existant, mais elle
    délègue au nouveau module pour éviter toute divergence.

    Args:
        since_days: si fourni, ne compte que les lignes des N derniers jours.
        agent: filtre par nom d'agent (claude, codex, solo, claude-1...).

    Returns:
        Nombre de submissions (status='submitted' OR 'confirmed') correspondant.
    """
    from services.submissions import _conn as _sub_conn  # local import (avoids cycle)
    sql = "SELECT COUNT(*) FROM submissions"
    params: list = []
    clauses: list[str] = []
    if since_days is not None:
        clauses.append("submitted_at > ?")
        params.append(time.time() - since_days * 86400)
    if agent:
        clauses.append("agent = ?")
        params.append(agent)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    with _sub_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row else 0
