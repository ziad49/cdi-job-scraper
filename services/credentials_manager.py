"""Credentials Manager — store and retrieve login info per domain.

Usage:
    from services.credentials_manager import creds
    info = creds.get('apec.fr')
    # info = {'email': 'you@example.com', 'password': '...', 'status': 'active', ...}
    creds.mark_logged_in('apec.fr')
    creds.mark_blocked('apec.fr', reason='anti-bot')
    creds.set('newsite.com', email='...', password='...', status='active')

Status values:
    - active : compte loggable avec email+mdp courants
    - needs_signup : compte n'existe pas encore, signup nécessaire
    - needs_magic_link : pas de password — magic link email obligatoire
    - blocked : compte bloqué (anti-bot, 2FA, captcha hard)
    - unknown : pas encore tenté

Pattern usage in apply scripts:
    domain = urlparse(url).netloc.lstrip('www.')
    c = creds.get(domain)
    if c['status'] == 'blocked':
        return 'skip_blocked'
    if c['status'] == 'needs_magic_link':
        return 'request_magic_link'
    # else: try login with c['email'] + c['password']
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from threading import Lock
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CREDS_FILE = os.path.join(ROOT, "credentials", "credentials.json")


class CredentialsManager:
    def __init__(self, path: str = CREDS_FILE):
        self.path = path
        self._lock = Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if not os.path.exists(self.path):
            return {"_meta": {"default_email": "", "default_password": ""}, "domains": {}}
        with open(self.path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2, ensure_ascii=False)
            f.write("\n")

    @staticmethod
    def _domain_from_url(url_or_domain: str) -> str:
        """Normalize a URL or domain to a key (strip www., scheme, path)."""
        if "://" in url_or_domain:
            host = urlparse(url_or_domain).netloc
        else:
            host = url_or_domain
        host = host.lower().strip()
        if host.startswith("www."):
            host = host[4:]
        return host

    @property
    def default_email(self) -> str:
        return self._data.get("_meta", {}).get("default_email", "")

    @property
    def default_password(self) -> str:
        return self._data.get("_meta", {}).get("default_password", "")

    def get(self, url_or_domain: str) -> dict:
        """Return credentials dict for a domain. Falls back to defaults if unknown.

        Always returns a dict with at minimum: email, password, status.
        """
        domain = self._domain_from_url(url_or_domain)
        with self._lock:
            entry = self._data.get("domains", {}).get(domain)
            if entry is None:
                # Unknown domain — return default
                return {
                    "domain": domain,
                    "email": self.default_email,
                    "password": self.default_password,
                    "status": "unknown",
                    "login_url": None,
                    "signup_url": None,
                    "form_pattern": {},
                    "last_login": None,
                    "notes": "New domain — using default credentials. Update entry after login.",
                }
            return {**entry, "domain": domain}

    def set(self, url_or_domain: str, **kwargs) -> None:
        """Create or update entry for a domain. Only updates the keys provided."""
        domain = self._domain_from_url(url_or_domain)
        with self._lock:
            self._data.setdefault("domains", {})
            existing = self._data["domains"].get(domain, {})
            # Set defaults for new entry
            if not existing:
                existing = {
                    "email": self.default_email,
                    "password": self.default_password,
                    "status": "unknown",
                    "login_url": None,
                    "signup_url": None,
                    "form_pattern": {},
                    "last_login": None,
                    "notes": "",
                }
            existing.update(kwargs)
            self._data["domains"][domain] = existing
            self._data.setdefault("_meta", {})["last_updated"] = datetime.now().strftime("%Y-%m-%d")
            self._save()

    def mark_logged_in(self, url_or_domain: str, notes: str | None = None):
        """Mark domain as active + update last_login."""
        update = {"status": "active", "last_login": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
        if notes:
            update["notes"] = notes
        self.set(url_or_domain, **update)

    def mark_signup_needed(self, url_or_domain: str, signup_url: str | None = None):
        kwargs = {"status": "needs_signup"}
        if signup_url:
            kwargs["signup_url"] = signup_url
        self.set(url_or_domain, **kwargs)

    def mark_magic_link(self, url_or_domain: str, notes: str | None = None):
        kwargs = {"status": "needs_magic_link", "password": None}
        if notes:
            kwargs["notes"] = notes
        self.set(url_or_domain, **kwargs)

    def mark_blocked(self, url_or_domain: str, reason: str = ""):
        notes = f"BLOCKED ({datetime.now().strftime('%Y-%m-%d')}): {reason}"
        self.set(url_or_domain, status="blocked", notes=notes)

    def should_attempt_login(self, url_or_domain: str) -> bool:
        c = self.get(url_or_domain)
        return c["status"] in ("active", "unknown") and bool(c.get("password"))

    def should_attempt_signup(self, url_or_domain: str) -> bool:
        c = self.get(url_or_domain)
        return c["status"] == "needs_signup"

    def needs_magic_link(self, url_or_domain: str) -> bool:
        return self.get(url_or_domain)["status"] == "needs_magic_link"

    def is_blocked(self, url_or_domain: str) -> bool:
        return self.get(url_or_domain)["status"] == "blocked"

    def list_domains(self) -> list[dict]:
        """Return all domains with their status (for dashboard / overview)."""
        with self._lock:
            return [
                {**entry, "domain": d}
                for d, entry in self._data.get("domains", {}).items()
            ]


# Singleton instance
creds = CredentialsManager()


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) > 1:
        cmd = sys.argv[1]
        if cmd == "list":
            for d in creds.list_domains():
                pwd_indicator = "🔑" if d.get("password") else "🪪"
                print(f"  {d['status']:18s} {pwd_indicator}  {d['domain']:35s}  last_login={d.get('last_login') or '-'}")
        elif cmd == "get" and len(sys.argv) > 2:
            print(json.dumps(creds.get(sys.argv[2]), indent=2, ensure_ascii=False))
        elif cmd == "set" and len(sys.argv) > 4:
            # py credentials_manager.py set <domain> <status> [notes]
            creds.set(sys.argv[2], status=sys.argv[3], notes=" ".join(sys.argv[4:]) if len(sys.argv) > 4 else "")
            print(f"Updated {sys.argv[2]} → status={sys.argv[3]}")
    else:
        print("Usage: py credentials_manager.py [list | get <domain> | set <domain> <status> [notes]]")
