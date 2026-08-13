import json
import time

from services import apply_locks


def test_agent_session_and_sandbox_are_prefixed(monkeypatch):
    monkeypatch.setenv("APPLY_AGENT", "codex")

    assert apply_locks.detect_agent() == "codex"
    assert apply_locks.agent_session(None, "wttj") == "codex-wttj"
    assert apply_locks.agent_sandbox() == ".playwright-cli-codex"


def test_solo_agent_keeps_legacy_names(monkeypatch):
    monkeypatch.setenv("APPLY_AGENT", "solo")

    assert apply_locks.agent_session(None, "wttj") == "wttj"
    assert apply_locks.agent_sandbox() == ".playwright-cli"
    assert apply_locks.agent_cdp_port() == 9222


def test_custom_agent_gets_stable_names_and_port(monkeypatch):
    monkeypatch.setenv("APPLY_AGENT", "codex-2")

    assert apply_locks.detect_agent() == "codex-2"
    assert apply_locks.agent_session(None, "wttj") == "codex-2-wttj"
    assert apply_locks.agent_sandbox() == ".playwright-cli-codex-2"

    port = apply_locks.agent_cdp_port()
    assert 9300 <= port < 9800
    assert apply_locks.agent_cdp_port() == port


def test_claim_offer_lock_is_atomic(tmp_path, monkeypatch):
    monkeypatch.setattr(apply_locks, "LOCK_DIR", tmp_path)

    assert apply_locks.claim_offer_lock("page-1", agent="codex") is True
    assert apply_locks.claim_offer_lock("page-1", agent="claude") is False

    lock = apply_locks.read_offer_lock("page-1")
    assert lock is not None
    assert lock.agent == "codex"


def test_stale_lock_is_reclaimed(tmp_path, monkeypatch):
    monkeypatch.setattr(apply_locks, "LOCK_DIR", tmp_path)
    lock_path = tmp_path / "page-1.json"
    lock_path.write_text(
        json.dumps({"page_id": "page-1", "agent": "codex", "created_at": time.time() - 100}),
        encoding="utf-8",
    )

    assert apply_locks.claim_offer_lock("page-1", agent="claude", ttl_seconds=1) is True
    assert apply_locks.read_offer_lock("page-1").agent == "claude"


def test_release_respects_owner_unless_forced(tmp_path, monkeypatch):
    monkeypatch.setattr(apply_locks, "LOCK_DIR", tmp_path)
    assert apply_locks.claim_offer_lock("page-1", agent="codex") is True

    assert apply_locks.release_offer_lock("page-1", agent="claude") is False
    assert apply_locks.release_offer_lock("page-1", agent="claude", force=True) is True
    assert apply_locks.read_offer_lock("page-1") is None
