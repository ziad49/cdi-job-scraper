"""
Submission ledger — source unique de vérité pour le compteur de candidatures.

Why this exists
---------------
Avant cette refonte, `mark_applied()` était appelé depuis `pipeline.py applied`,
une commande que l'agent pouvait oublier. La barrière `pre_submit_gate.py`,
elle, est OBLIGATOIRE avant chaque submit : sans elle, aucune candidature ne
part. On enregistre donc la ligne LÀ — au moment où les 4 invariants passent.
Plus aucun chemin ne contourne le compteur.

Modèle
------
Table `submissions` (dans `.apply-state/offers.db`, mode WAL pour écritures
concurrentes par 2+ agents) :

    page_id      TEXT PRIMARY KEY     -- idempotence + dédup multi-passage gate
    agent        TEXT
    entreprise   TEXT
    poste        TEXT
    url          TEXT
    ats_type     TEXT
    cv_kind      TEXT
    submitted_at REAL NOT NULL        -- timestamp UTC du passage barrière
    confirmed_at REAL                 -- nullable, rempli par `pipeline.py applied`
    status       TEXT NOT NULL        -- 'submitted' | 'confirmed'

API
---
    mark_submitted(...) → bool        # True si nouvelle ligne, False si déjà là
    mark_confirmed(...) → str          # 'updated' | 'already' | 'created'
    get_counts() → dict                # totaux, breakdowns par agent, fenêtres
    list_recent(limit, status=None) → list[dict]
    get_submission(page_id) → dict | None
    migrate_from_applied_tracker() → int   # importe le legacy une fois pour toutes

Robustness
----------
- `journal_mode=WAL` + `busy_timeout=5000` : 2 agents peuvent écrire en parallèle.
- Retry court (5×50 ms) sur `database is locked` au cas où.
- `INSERT OR IGNORE` côté gate : aucun double-comptage même si la barrière est
  passée 2 fois sur la même offre.
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Optional

_DB_PATH = Path(os.environ.get("OFFER_CACHE_DB", ".apply-state/offers.db"))
_RETRY_ATTEMPTS = 20
_RETRY_DELAY = 0.05  # seconds (total budget ≈ 1 s; WAL + busy_timeout do most of the work)


def _db_path() -> Path:
    """Resolved at call time so tests can monkeypatch OFFER_CACHE_DB."""
    return Path(os.environ.get("OFFER_CACHE_DB", str(_DB_PATH)))


def _conn() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS submissions (
            page_id      TEXT PRIMARY KEY,
            agent        TEXT,
            entreprise   TEXT,
            poste        TEXT,
            url          TEXT,
            ats_type     TEXT,
            cv_kind      TEXT,
            submitted_at REAL NOT NULL,
            confirmed_at REAL,
            status       TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sub_status ON submissions(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sub_agent ON submissions(agent)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sub_submitted_at ON submissions(submitted_at)")
    conn.commit()
    return conn


def _exec(conn: sqlite3.Connection, sql: str, params=()):
    """Execute with retry on transient 'database is locked' (WAL + busy_timeout
    should cover most contention, retry is a belt-and-suspenders)."""
    last = None
    for _ in range(_RETRY_ATTEMPTS):
        try:
            return conn.execute(sql, params)
        except sqlite3.OperationalError as e:
            if "locked" not in str(e).lower():
                raise
            last = e
            time.sleep(_RETRY_DELAY)
    if last:
        raise last


# ─── Writes ──────────────────────────────────────────────────────────────────

def mark_submitted(
    *,
    page_id: str,
    agent: str = "",
    entreprise: str = "",
    poste: str = "",
    url: str = "",
    ats_type: str = "",
    cv_kind: str = "",
    now: Optional[float] = None,
) -> bool:
    """Register a new submission. Returns True if a row was inserted, False if
    the page_id was already in the ledger (idempotent — gate re-runs do NOT
    double-count). Empty page_id is rejected (no key → cannot dedup)."""
    if not page_id:
        return False
    ts = time.time() if now is None else now
    with _conn() as conn:
        cur = _exec(
            conn,
            """INSERT OR IGNORE INTO submissions
               (page_id, agent, entreprise, poste, url, ats_type, cv_kind,
                submitted_at, confirmed_at, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 'submitted')""",
            (page_id, agent, entreprise, poste, url, ats_type, cv_kind, ts),
        )
        return cur.rowcount == 1


def mark_confirmed(
    *,
    page_id: str,
    agent: str = "",
    entreprise: str = "",
    poste: str = "",
    url: str = "",
    ats_type: str = "",
    cv_kind: str = "",
    now: Optional[float] = None,
) -> str:
    """Reconcile a submission into the 'confirmed' status (called by
    `pipeline.py applied`).

    Returns one of:
        'updated' — existed as 'submitted', now 'confirmed'.
        'already' — was already 'confirmed', no-op.
        'created' — no row existed; created with submitted_at==confirmed_at==now.
                    This is the "gate was bypassed (--force or out-of-band)"
                    case — the row is still counted so totals stay correct.
        'noop'    — empty page_id, cannot track.
    """
    if not page_id:
        return "noop"
    ts = time.time() if now is None else now
    with _conn() as conn:
        row = _exec(conn,
            "SELECT status FROM submissions WHERE page_id = ?", (page_id,)
        ).fetchone()
        if row is None:
            _exec(
                conn,
                """INSERT INTO submissions
                   (page_id, agent, entreprise, poste, url, ats_type, cv_kind,
                    submitted_at, confirmed_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed')""",
                (page_id, agent, entreprise, poste, url, ats_type, cv_kind, ts, ts),
            )
            return "created"
        if row[0] == "confirmed":
            return "already"
        _exec(
            conn,
            """UPDATE submissions
               SET status='confirmed', confirmed_at=?,
                   agent      = COALESCE(NULLIF(agent,''),      ?),
                   entreprise = COALESCE(NULLIF(entreprise,''), ?),
                   poste      = COALESCE(NULLIF(poste,''),      ?),
                   url        = COALESCE(NULLIF(url,''),        ?),
                   ats_type   = COALESCE(NULLIF(ats_type,''),   ?),
                   cv_kind    = COALESCE(NULLIF(cv_kind,''),    ?)
               WHERE page_id=?""",
            (ts, agent, entreprise, poste, url, ats_type, cv_kind, page_id),
        )
        return "updated"


# ─── Reads ───────────────────────────────────────────────────────────────────

def get_counts() -> dict:
    """Aggregate counts for the dashboard and any agent display.

    Returns:
        total            int — toutes les lignes
        total_submitted  int — status='submitted' (envoyées, sans accusé)
        total_confirmed  int — status='confirmed' (réconciliées)
        today            int — submitted_at >= minuit local
        last_7_days      int — submitted_at >= now - 7d
        per_agent        dict[str,int]
        per_status       dict[str,int]
    """
    import datetime as _dt
    midnight = _dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    last_7d = time.time() - 7 * 86400
    with _conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
        total_submitted = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE status='submitted'"
        ).fetchone()[0]
        total_confirmed = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE status='confirmed'"
        ).fetchone()[0]
        today = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE submitted_at >= ?", (midnight,)
        ).fetchone()[0]
        last_7 = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE submitted_at >= ?", (last_7d,)
        ).fetchone()[0]
        per_agent_rows = conn.execute(
            "SELECT COALESCE(NULLIF(agent,''),'?'), COUNT(*) "
            "FROM submissions GROUP BY agent"
        ).fetchall()
        per_status_rows = conn.execute(
            "SELECT status, COUNT(*) FROM submissions GROUP BY status"
        ).fetchall()
    return {
        "total": total,
        "total_submitted": total_submitted,
        "total_confirmed": total_confirmed,
        "today": today,
        "last_7_days": last_7,
        "per_agent": {a or "?": c for a, c in per_agent_rows},
        "per_status": {s: c for s, c in per_status_rows},
    }


def list_recent(limit: int = 50, status: Optional[str] = None) -> list[dict]:
    sql = (
        "SELECT page_id, agent, entreprise, poste, url, ats_type, cv_kind, "
        "submitted_at, confirmed_at, status FROM submissions"
    )
    params: list = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY submitted_at DESC LIMIT ?"
    params.append(limit)
    cols = (
        "page_id", "agent", "entreprise", "poste", "url", "ats_type",
        "cv_kind", "submitted_at", "confirmed_at", "status",
    )
    with _conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def get_submission(page_id: str) -> Optional[dict]:
    if not page_id:
        return None
    cols = (
        "page_id", "agent", "entreprise", "poste", "url", "ats_type",
        "cv_kind", "submitted_at", "confirmed_at", "status",
    )
    with _conn() as conn:
        row = conn.execute(
            "SELECT " + ", ".join(cols) + " FROM submissions WHERE page_id = ?",
            (page_id,),
        ).fetchone()
    return dict(zip(cols, row)) if row else None


def list_pending_confirmation(older_than_hours: float = 24.0) -> list[dict]:
    """Return submissions older than N hours that are still 'submitted'
    (= no `pipeline.py applied` ran). Used by the reconciliation script."""
    cutoff = time.time() - older_than_hours * 3600
    cols = (
        "page_id", "agent", "entreprise", "poste", "url", "ats_type",
        "cv_kind", "submitted_at", "confirmed_at", "status",
    )
    with _conn() as conn:
        rows = conn.execute(
            "SELECT " + ", ".join(cols) + " FROM submissions "
            "WHERE status='submitted' AND submitted_at < ? ORDER BY submitted_at DESC",
            (cutoff,),
        ).fetchall()
    return [dict(zip(cols, r)) for r in rows]


# ─── Migration (one-shot, idempotent) ────────────────────────────────────────

def migrate_from_applied_tracker() -> int:
    """One-shot import: copy rows from the legacy `applications` table
    (services/applied_tracker.py) into `submissions` with status='confirmed'.
    Returns the number of newly-inserted rows. Re-runnable safely.

    For rows whose page_id is empty (legacy data without a Notion id), we
    synthesize a stable id `legacy-<sha1[:24]>` from URL+entreprise — the same
    key applied_tracker uses for dedup. This guarantees idempotence even on
    re-migration.
    """
    import hashlib
    inserted = 0
    with _conn() as conn:
        try:
            rows = conn.execute(
                "SELECT page_id, url, entreprise, poste, ville, source, applied_at "
                "FROM applications"
            ).fetchall()
        except sqlite3.OperationalError:
            return 0  # legacy table not present (fresh DB)
        for page_id, url, entreprise, poste, _ville, source, applied_at in rows:
            if not page_id:
                key = f"{url or ''}|{entreprise or ''}"
                page_id = "legacy-" + hashlib.sha1(key.encode()).hexdigest()[:24]
            ts = applied_at or time.time()
            cur = _exec(
                conn,
                """INSERT OR IGNORE INTO submissions
                   (page_id, agent, entreprise, poste, url, ats_type, cv_kind,
                    submitted_at, confirmed_at, status)
                   VALUES (?, ?, ?, ?, ?, '', '', ?, ?, 'confirmed')""",
                (page_id, source or "", entreprise, poste, url, ts, ts),
            )
            if cur.rowcount == 1:
                inserted += 1
    return inserted


def count_legacy_rows() -> int:
    """Count rows in the legacy `applications` table for migration verification."""
    with _conn() as conn:
        try:
            return conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        except sqlite3.OperationalError:
            return 0


# ─── CLI ─────────────────────────────────────────────────────────────────────

def _main(argv: list[str]) -> int:
    import json
    import sys

    if not argv:
        print("usage: python -m services.submissions "
              "{counts|migrate|recent|pending|get <page_id>}", file=sys.stderr)
        return 2

    cmd = argv[0]
    if cmd == "counts":
        print(json.dumps(get_counts(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "migrate":
        legacy = count_legacy_rows()
        n = migrate_from_applied_tracker()
        print(json.dumps({
            "legacy_rows": legacy,
            "newly_inserted": n,
            "submissions_total_after": get_counts()["total"],
        }, indent=2))
        return 0
    if cmd == "recent":
        limit = int(argv[1]) if len(argv) > 1 else 20
        print(json.dumps(list_recent(limit=limit), ensure_ascii=False, indent=2, default=str))
        return 0
    if cmd == "pending":
        hours = float(argv[1]) if len(argv) > 1 else 24.0
        print(json.dumps(list_pending_confirmation(older_than_hours=hours),
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if cmd == "get":
        if len(argv) < 2:
            print("usage: ... get <page_id>", file=sys.stderr)
            return 2
        sub = get_submission(argv[1])
        print(json.dumps(sub, ensure_ascii=False, indent=2, default=str))
        return 0 if sub else 2

    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(_main(sys.argv[1:]))
