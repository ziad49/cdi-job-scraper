"""Local offer locks for parallel application agents.

The lock is intentionally local and filesystem based: Codex and Claude Code run
from the same workspace on the same machine, so atomic file creation is enough
to prevent both agents from taking the same Notion page at the same time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import hashlib
import socket
from pathlib import Path
import re
import time


DEFAULT_LOCK_TTL_SECONDS = 6 * 60 * 60
LOCK_DIR = Path(os.environ.get("APPLY_LOCK_DIR", ".apply-locks"))
_FIXED_CDP_PORTS = {
    "solo": 9222,
    "codex": 9224,
    "claude": 9225,
    "claude-chrome": 9499,  # Chromium 1223 with Claude for Chrome extension loaded
}
_CUSTOM_CDP_BASE = 9300
_CUSTOM_CDP_SPAN = 500


@dataclass(frozen=True)
class OfferLock:
    page_id: str
    agent: str
    created_at: float
    metadata: dict

    @property
    def age_seconds(self) -> float:
        return max(0.0, time.time() - self.created_at)

    @property
    def created_at_iso(self) -> str:
        return datetime.fromtimestamp(self.created_at, timezone.utc).isoformat()


def detect_agent(agent: str | None = None) -> str:
    """Return a stable agent name for lock/sandbox/session names."""
    explicit = (agent or os.environ.get("APPLY_AGENT") or "").strip().lower()
    if explicit:
        return _sanitize_agent(explicit)

    if os.environ.get("CODEX_SHELL") or os.environ.get("CODEX_THREAD_ID"):
        return "codex"

    for env_name in ("CLAUDE_CODE", "CLAUDECODE", "ANTHROPIC_CLAUDE_CODE"):
        if os.environ.get(env_name):
            return "claude"

    return "solo"


def agent_session(agent: str | None, session: str) -> str:
    """Return the playwright-cli session name for an agent."""
    resolved = detect_agent(agent)
    if resolved == "solo":
        return session
    return f"{resolved}-{session}"


def agent_sandbox(agent: str | None = None) -> str:
    """Return the upload sandbox directory for an agent."""
    override = os.environ.get("PLAYWRIGHT_SANDBOX")
    if override:
        return override
    resolved = detect_agent(agent)
    if resolved == "solo":
        return ".playwright-cli"
    return f".playwright-cli-{resolved}"


def agent_cdp_port(agent: str | None = None) -> int:
    """Return the Chrome CDP port for an agent. **Deterministic** — same agent
    name always returns the same port, whether Chrome is currently running on
    that port or not.

    Why determinism matters: multiple callers must agree on the port — the
    bash script that launches Chrome (`start_browsers.sh`), the agent CLI
    (`pipeline.py claim`), the pre-submit gate (`scripts/pre_submit_gate.py`).
    A previous implementation probed `_port_is_listening` and returned the
    first FREE port, which broke `pre_submit_gate.py`: once Chrome was bound
    to the agent's port, the next call to `agent_cdp_port` skipped it and
    returned a different (free) port, so the gate couldn't reach Chrome.

    Solo/Codex/Claude keep fixed ports (legacy, also stable). Custom agent
    names get a deterministic port in [9300, 9799] via blake2s hash.

    To prevent two custom agents from colliding silently, run the
    `python -m services.apply_locks cdp-port <agent>` CLI and read the
    returned value: same agent → same port, two different names that hash
    to the same offset → same port (use a different name to avoid).
    """
    resolved = detect_agent(agent)
    fixed = _FIXED_CDP_PORTS.get(resolved)
    if fixed is not None:
        return fixed

    digest = hashlib.blake2s(resolved.encode("utf-8"), digest_size=2).digest()
    offset = int.from_bytes(digest, "big") % _CUSTOM_CDP_SPAN
    return _CUSTOM_CDP_BASE + offset


def _port_is_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def claim_offer_lock(
    page_id: str,
    *,
    agent: str | None = None,
    metadata: dict | None = None,
    ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
) -> bool:
    """Atomically claim an offer page.

    Returns False when another fresh lock already exists. Stale locks are
    deleted and retried once.
    """
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    path = _lock_path(page_id)
    resolved_agent = detect_agent(agent)
    payload = {
        "page_id": page_id,
        "agent": resolved_agent,
        "created_at": time.time(),
        "created_at_iso": datetime.now(timezone.utc).isoformat(),
        "pid": os.getpid(),
        "metadata": metadata or {},
    }

    for _ in range(2):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        except FileExistsError:
            if _is_stale(path, ttl_seconds):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                continue
            return False

        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        return True

    return False


def release_offer_lock(
    page_id: str,
    *,
    agent: str | None = None,
    force: bool = False,
) -> bool:
    """Release a local offer lock.

    By default an agent only releases its own lock. Use force=True for cleanup
    commands or when a terminal Notion status was already written.
    """
    path = _lock_path(page_id)
    if not path.exists():
        return True

    if not force:
        lock = read_offer_lock(page_id)
        if lock and lock.agent != detect_agent(agent):
            return False

    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return True


def read_offer_lock(page_id: str) -> OfferLock | None:
    path = _lock_path(page_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    return OfferLock(
        page_id=data.get("page_id", page_id),
        agent=data.get("agent", "unknown"),
        created_at=float(data.get("created_at") or 0),
        metadata=data.get("metadata") or {},
    )


def is_offer_locked(page_id: str, *, ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS) -> bool:
    path = _lock_path(page_id)
    if not path.exists():
        return False
    if _is_stale(path, ttl_seconds):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return False
    return True


def list_offer_locks(*, ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS) -> list[OfferLock]:
    if not LOCK_DIR.exists():
        return []

    locks: list[OfferLock] = []
    for path in sorted(LOCK_DIR.glob("*.json")):
        page_id = path.stem
        if _is_stale(path, ttl_seconds):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            continue
        lock = read_offer_lock(page_id)
        if lock:
            locks.append(lock)
    return locks


def _sanitize_agent(agent: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", agent.strip().lower()).strip("-")
    return cleaned or "solo"


def _safe_page_id(page_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", page_id).strip("-")


def _lock_path(page_id: str) -> Path:
    return LOCK_DIR / f"{_safe_page_id(page_id)}.json"


def _is_stale(path: Path, ttl_seconds: int) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        created_at = float(data.get("created_at") or path.stat().st_mtime)
    except (OSError, json.JSONDecodeError, ValueError):
        try:
            created_at = path.stat().st_mtime
        except OSError:
            return False
    return (time.time() - created_at) > ttl_seconds


# ─── CLI ──────────────────────────────────────────────────────────────────────
# Tiny CLI so bash (start_browsers.sh, gc_browsers.ps1) can resolve the port
# from the same source of truth as Python. Usage:
#   python -m services.apply_locks cdp-port <agent>
#   python -m services.apply_locks sandbox <agent>
#   python -m services.apply_locks session <agent> <key>     # key: wttj|hellowork|workday|...

def _main(argv: list[str]) -> int:
    import sys
    if len(argv) < 2:
        print("usage: python -m services.apply_locks "
              "{cdp-port|sandbox|session} <agent> [key]", file=sys.stderr)
        return 2
    cmd = argv[0]
    agent = argv[1]
    if cmd in ("cdp-port", "port"):
        print(agent_cdp_port(agent))
        return 0
    if cmd == "sandbox":
        print(agent_sandbox(agent))
        return 0
    if cmd == "session":
        if len(argv) < 3:
            print("usage: ... session <agent> <key>", file=sys.stderr)
            return 2
        print(agent_session(agent, argv[2]))
        return 0
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(_main(sys.argv[1:]))
