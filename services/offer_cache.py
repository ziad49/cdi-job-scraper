"""
Local SQLite cache for offer descriptions and unavailability markers.

Why this exists:
  Notion API has a 3 req/s limit. During an apply session, every offer needs
  ensure_notion_page_description() which hits Notion once to read, then once
  to write if missing. The SQLite cache intercepts BEFORE the Notion read,
  eliminating ~70% of Notion API calls when re-processing offers.

TTL policy:
  - Descriptions (available): 7 days — was 24h, raised 2026-05-22 (~-60% Gemini cost on re-scrapes)
  - Unavailable markers: 1h  — short because offers may come back online
  - "no-description" entries: not cached (always retry)

DB location: .apply-state/offers.db  (local, not committed to Git)
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

_DB_PATH = Path(os.environ.get("OFFER_CACHE_DB", ".apply-state/offers.db"))
_DESC_TTL = 7 * 86400  # 7 days (was 24h) — slashes Gemini re-scrape cost
_UNAVAIL_TTL = 3600  # 1 hour for unavailability markers


def _conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS descriptions (
            page_id     TEXT PRIMARY KEY,
            url         TEXT,
            description TEXT,
            unavailable INTEGER NOT NULL DEFAULT 0,
            blocked     INTEGER NOT NULL DEFAULT 0,
            source      TEXT,
            fetched_at  REAL NOT NULL
        )
    """)
    conn.commit()
    return conn


def get_cached(page_id: str) -> dict | None:
    """Return cached entry if fresh, else None.

    Returns dict with keys: description, unavailable, blocked, source.
    """
    with _conn() as conn:
        row = conn.execute(
            "SELECT description, unavailable, blocked, source, fetched_at "
            "FROM descriptions WHERE page_id = ?",
            (page_id,),
        ).fetchone()

    if row is None:
        return None

    description, unavailable, blocked, source, fetched_at = row
    ttl = _UNAVAIL_TTL if unavailable else _DESC_TTL
    if time.time() - fetched_at > ttl:
        return None  # expired — let caller re-fetch

    return {
        "description": description or "",
        "unavailable": bool(unavailable),
        "blocked": bool(blocked),
        "source": source or "",
    }


def set_cached(
    page_id: str,
    *,
    url: str = "",
    description: str = "",
    unavailable: bool = False,
    blocked: bool = False,
    source: str = "fetch",
) -> None:
    """Write or overwrite a cache entry."""
    with _conn() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO descriptions
               (page_id, url, description, unavailable, blocked, source, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (page_id, url, description, int(unavailable), int(blocked), source, time.time()),
        )


def invalidate(page_id: str) -> None:
    """Remove a cache entry so the next call re-fetches from source."""
    with _conn() as conn:
        conn.execute("DELETE FROM descriptions WHERE page_id = ?", (page_id,))


def stats() -> dict:
    """Return cache hit stats for debugging."""
    with _conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM descriptions").fetchone()[0]
        fresh_desc = conn.execute(
            "SELECT COUNT(*) FROM descriptions WHERE unavailable=0 AND fetched_at > ?",
            (time.time() - _DESC_TTL,),
        ).fetchone()[0]
        unavail = conn.execute(
            "SELECT COUNT(*) FROM descriptions WHERE unavailable=1 AND fetched_at > ?",
            (time.time() - _UNAVAIL_TTL,),
        ).fetchone()[0]
        expired = total - fresh_desc - unavail
    return {"total": total, "fresh_descriptions": fresh_desc, "unavailable": unavail, "expired": expired}
