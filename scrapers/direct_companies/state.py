"""SQLite state store — résumable, idempotent, WAL.

Une seule table par phase. Chaque ligne = entreprise unique (siren ou name+ville).
Les transitions de phase sont enregistrées en `phase` + `phase_updated_at`.

Le pipeline peut s'arrêter à n'importe quel point et reprendre sans perte.
"""
from __future__ import annotations
import sqlite3
import json
import time
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterator, Optional

DB_PATH = Path(__file__).resolve().parent.parent.parent / ".tmp" / "direct_companies.db"

# Ordre canonique des phases. Une entrée passe de l'une à la suivante.
PHASES = (
    "seeded",      # entreprise connue (nom + éventuellement siren)
    "enriched",    # domaine web résolu
    "crawled",     # pages candidates récupérées
    "extracted",   # Gemini a tourné, offres extraites (ou rien)
    "pushed",      # offres insérées dans Notion
    "skipped",     # terminal — domaine introuvable / robots disallow / 0 offre
    "errored",     # terminal — erreur fatale (avec dernier message)
)


@dataclass
class Company:
    key: str                       # clé unique stable (siren si dispo, sinon slug nom+ville)
    name: str
    siren: Optional[str] = None
    naf: Optional[str] = None
    ville: Optional[str] = None
    effectif: Optional[str] = None
    domain: Optional[str] = None   # rempli en phase enrich
    careers_url: Optional[str] = None
    phase: str = "seeded"
    phase_updated_at: float = 0.0
    error: Optional[str] = None
    extra: Optional[dict] = None   # JSON libre (réponse Gemini brute, etc.)


SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    siren TEXT,
    naf TEXT,
    ville TEXT,
    effectif TEXT,
    domain TEXT,
    careers_url TEXT,
    phase TEXT NOT NULL DEFAULT 'seeded',
    phase_updated_at REAL NOT NULL DEFAULT 0,
    error TEXT,
    extra TEXT
);
CREATE INDEX IF NOT EXISTS idx_phase ON companies(phase);
CREATE INDEX IF NOT EXISTS idx_domain ON companies(domain) WHERE domain IS NOT NULL;

CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_key TEXT NOT NULL,
    titre TEXT NOT NULL,
    ville TEXT,
    description TEXT,
    url TEXT NOT NULL,
    apply_method TEXT,            -- "form" | "email:..." | "lien:..."
    raw_extract TEXT,             -- JSON Gemini brut
    pushed_at REAL,               -- NULL = pas encore dans Notion
    notion_page_id TEXT,
    created_at REAL NOT NULL DEFAULT (strftime('%s','now')),
    UNIQUE(company_key, titre, ville)
);
CREATE INDEX IF NOT EXISTS idx_offers_company ON offers(company_key);
CREATE INDEX IF NOT EXISTS idx_offers_pushed ON offers(pushed_at) WHERE pushed_at IS NULL;
"""


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)  # autocommit
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


def init_db() -> None:
    with _conn() as c:
        c.executescript(SCHEMA)


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Wrap multiple statements en une transaction (les writes async)."""
    c = _conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    finally:
        c.close()


# ─── Companies ────────────────────────────────────────────────────────────────

def upsert_company(co: Company) -> None:
    """Insert si nouveau, update si déjà présent (sans écraser les phases plus avancées)."""
    co.phase_updated_at = time.time()
    extra_json = json.dumps(co.extra, ensure_ascii=False) if co.extra else None
    with _conn() as c:
        c.execute(
            """
            INSERT INTO companies (key,name,siren,naf,ville,effectif,domain,careers_url,phase,phase_updated_at,error,extra)
            VALUES (:key,:name,:siren,:naf,:ville,:effectif,:domain,:careers_url,:phase,:phase_updated_at,:error,:extra)
            ON CONFLICT(key) DO UPDATE SET
                name=COALESCE(excluded.name, companies.name),
                siren=COALESCE(excluded.siren, companies.siren),
                naf=COALESCE(excluded.naf, companies.naf),
                ville=COALESCE(excluded.ville, companies.ville),
                effectif=COALESCE(excluded.effectif, companies.effectif),
                domain=COALESCE(excluded.domain, companies.domain),
                careers_url=COALESCE(excluded.careers_url, companies.careers_url)
            """,
            {**asdict(co), "extra": extra_json},
        )


def set_phase(key: str, phase: str, *, error: Optional[str] = None,
              domain: Optional[str] = None, careers_url: Optional[str] = None,
              extra: Optional[dict] = None) -> None:
    assert phase in PHASES, f"phase inconnue: {phase}"
    fields = {"phase": phase, "phase_updated_at": time.time(), "error": error}
    if domain is not None: fields["domain"] = domain
    if careers_url is not None: fields["careers_url"] = careers_url
    if extra is not None: fields["extra"] = json.dumps(extra, ensure_ascii=False)
    sets = ", ".join(f"{k}=:{k}" for k in fields)
    with _conn() as c:
        c.execute(f"UPDATE companies SET {sets} WHERE key=:key", {**fields, "key": key})


def companies_in_phase(phase: str, limit: Optional[int] = None) -> list[Company]:
    sql = "SELECT * FROM companies WHERE phase=? ORDER BY phase_updated_at"
    args: tuple = (phase,)
    if limit:
        sql += " LIMIT ?"; args += (limit,)
    with _conn() as c:
        rows = c.execute(sql, args).fetchall()
    return [_row_to_company(r) for r in rows]


def get_company(key: str) -> Optional[Company]:
    with _conn() as c:
        r = c.execute("SELECT * FROM companies WHERE key=?", (key,)).fetchone()
    return _row_to_company(r) if r else None


def _row_to_company(r: sqlite3.Row) -> Company:
    extra = json.loads(r["extra"]) if r["extra"] else None
    return Company(
        key=r["key"], name=r["name"], siren=r["siren"], naf=r["naf"],
        ville=r["ville"], effectif=r["effectif"], domain=r["domain"],
        careers_url=r["careers_url"], phase=r["phase"],
        phase_updated_at=r["phase_updated_at"], error=r["error"], extra=extra,
    )


# ─── Offers ───────────────────────────────────────────────────────────────────

def add_offer(company_key: str, titre: str, ville: str, description: str, url: str,
              apply_method: str, raw_extract: dict) -> Optional[int]:
    """Insère une offre. Retourne id ou None si doublon (UNIQUE constraint)."""
    with _conn() as c:
        try:
            cur = c.execute(
                """INSERT INTO offers (company_key,titre,ville,description,url,apply_method,raw_extract)
                   VALUES (?,?,?,?,?,?,?)""",
                (company_key, titre, ville, description, url, apply_method, json.dumps(raw_extract, ensure_ascii=False))
            )
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None


def unpushed_offers() -> list[sqlite3.Row]:
    with _conn() as c:
        return c.execute("SELECT * FROM offers WHERE pushed_at IS NULL").fetchall()


def mark_offer_pushed(offer_id: int, notion_page_id: str) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE offers SET pushed_at=strftime('%s','now'), notion_page_id=? WHERE id=?",
            (notion_page_id, offer_id),
        )


# ─── Stats / progress ─────────────────────────────────────────────────────────

def counts_by_phase() -> dict[str, int]:
    with _conn() as c:
        rows = c.execute("SELECT phase, COUNT(*) AS n FROM companies GROUP BY phase").fetchall()
    return {r["phase"]: r["n"] for r in rows}
