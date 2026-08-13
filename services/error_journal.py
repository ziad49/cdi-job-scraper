"""
Journal central des erreurs du pipeline d'apply.

Why this exists
---------------
Une erreur silencieuse pendant une candidature = une offre perdue. On a besoin
d'un journal append-only par agent qui capture *tout* ce qui plante, même les
exceptions non gérées remontant tout en haut de la boucle.

Format : 1 ligne JSON par incident, dans `logs/errors-<agent>.jsonl`.
Fields:
  - ts          : ISO timestamp UTC
  - agent       : codex / claude / solo
  - page_id     : Notion page_id de l'offre (si connue)
  - entreprise  : nom de l'entreprise (si connu)
  - poste       : intitulé du poste (si connu)
  - step        : étape du pipeline où l'erreur survient
  - kind        : type d'exception (ex. requests.HTTPError)
  - message     : str(exception)
  - traceback   : traceback complet (multi-ligne, échappé dans la chaîne JSON)

Usage
-----
    from services.error_journal import log_error, error_handler

    try:
        run_apply_for_offer(offer)
    except Exception as exc:
        log_error(exc, page_id=offer["page_id"], entreprise=offer["entreprise"],
                  step="apply", agent="claude")
        # decide whether to re-raise or skip to next offer

    # Or as a context manager:
    with error_handler(page_id=..., entreprise=..., step="submit", agent="claude"):
        click_submit()

Add new entries to `LESSONS.md` after each unique root cause to grow the
prevention checklist.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

_LOG_DIR = Path(os.environ.get("ERROR_JOURNAL_DIR", "logs"))


def _journal_path(agent: Optional[str]) -> Path:
    name = (agent or "solo").strip().lower() or "solo"
    return _LOG_DIR / f"errors-{name}.jsonl"


def log_error(
    exc: BaseException,
    *,
    agent: Optional[str] = None,
    page_id: str = "",
    entreprise: str = "",
    poste: str = "",
    step: str = "",
    extra: Optional[dict] = None,
) -> Path:
    """Append one JSON line to logs/errors-<agent>.jsonl. Never raises."""
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "agent": agent or os.environ.get("APPLY_AGENT", "solo"),
        "page_id": page_id,
        "entreprise": entreprise,
        "poste": poste,
        "step": step,
        "kind": exc.__class__.__name__,
        "message": str(exc),
        "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
    }
    if extra:
        record["extra"] = extra
    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = _journal_path(record["agent"])
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return path
    except Exception as inner:
        # Never let the journal swallow the original error or crash the caller.
        print(f"[ERROR_JOURNAL] failed to log: {inner}", file=sys.stderr)
        return _journal_path(record["agent"])


@contextmanager
def error_handler(
    *,
    agent: Optional[str] = None,
    page_id: str = "",
    entreprise: str = "",
    poste: str = "",
    step: str = "",
    reraise: bool = True,
) -> Iterator[None]:
    """Try/except wrapper that always journals before re-raising (or swallowing)."""
    try:
        yield
    except Exception as exc:
        log_error(exc, agent=agent, page_id=page_id, entreprise=entreprise,
                  poste=poste, step=step)
        if reraise:
            raise


def journaled_cli(step: str):
    """Decorator for argparse `cmd_*` functions.

    Catches any exception raised by the wrapped function, journals it under
    `logs/errors-<agent>.jsonl` enriched with whatever fields the argparse
    Namespace exposes (agent, page_id, entreprise, poste, url, status), then
    re-raises so the caller (Python interpreter, agent CLI) still sees a
    non-zero exit. SystemExit is journaled only when its code is truthy
    (== a real failure exit), not on a clean `sys.exit(0)`.
    """
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(args):
            try:
                return fn(args)
            except SystemExit as e:
                if e.code and not getattr(e, "_already_journaled", False):
                    _log_from_args(SystemExit(f"exit {e.code}"), args, step)
                raise
            except BaseException as exc:
                _log_from_args(exc, args, step)
                raise
        return wrapper
    return deco


def _log_from_args(exc: BaseException, args, step: str) -> None:
    """Extract context from an argparse Namespace and journal the exception."""
    def _get(name: str) -> str:
        try:
            v = getattr(args, name, "") or ""
        except Exception:
            v = ""
        return str(v) if v is not None else ""

    extra = {k: _get(k) for k in ("url", "status", "ats_type", "new_status") if _get(k)}
    log_error(
        exc if isinstance(exc, BaseException) else RuntimeError(str(exc)),
        agent=_get("agent") or None,
        page_id=_get("page_id"),
        entreprise=_get("entreprise"),
        poste=_get("poste"),
        step=step,
        extra=extra or None,
    )


def tail(agent: Optional[str] = None, n: int = 10) -> list[dict]:
    """Return the last N error records for an agent (newest last)."""
    path = _journal_path(agent)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[dict] = []
    for line in lines[-n:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
