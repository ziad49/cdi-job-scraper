"""Gmail reader via IMAP + app password.

Used to fetch verification codes and status emails during auto-apply.
Requires GMAIL_USER and GMAIL_APP_PASSWORD in .env.
"""
from __future__ import annotations

import email
import email.header
import imaplib
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import Message
from typing import Iterable

logger = logging.getLogger(__name__)

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993


@dataclass
class GmailMessage:
    uid: str
    subject: str
    sender: str
    date: datetime
    body_text: str
    body_html: str

    @property
    def body(self) -> str:
        return self.body_text or self.body_html


def _decode_header(value: str) -> str:
    if not value:
        return ""
    parts = email.header.decode_header(value)
    out = []
    for text, charset in parts:
        if isinstance(text, bytes):
            try:
                out.append(text.decode(charset or "utf-8", errors="replace"))
            except LookupError:
                out.append(text.decode("utf-8", errors="replace"))
        else:
            out.append(text)
    return "".join(out)


def _extract_bodies(msg: Message) -> tuple[str, str]:
    text_body = ""
    html_body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if str(part.get("Content-Disposition", "")).startswith("attachment"):
                continue
            if ctype == "text/plain" and not text_body:
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                text_body = payload.decode(charset, errors="replace")
            elif ctype == "text/html" and not html_body:
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                html_body = payload.decode(charset, errors="replace")
    else:
        payload = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        decoded = payload.decode(charset, errors="replace")
        if msg.get_content_type() == "text/html":
            html_body = decoded
        else:
            text_body = decoded
    return text_body, html_body


def _connect() -> imaplib.IMAP4_SSL:
    user = os.getenv("GMAIL_USER") or os.getenv("EMAIL_FROM")
    pwd = os.getenv("GMAIL_APP_PASSWORD")
    if not user or not pwd:
        raise RuntimeError(
            "GMAIL_USER and GMAIL_APP_PASSWORD must be set in environment"
        )
    pwd = pwd.replace(" ", "")
    conn = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    conn.login(user, pwd)
    return conn


def _build_search(
    sender: str | None,
    subject: str | None,
    since_minutes: int | None,
    unseen_only: bool,
) -> list[str]:
    parts: list[str] = []
    if unseen_only:
        parts.append("UNSEEN")
    if sender:
        parts += ["FROM", f'"{sender}"']
    if subject:
        parts += ["SUBJECT", f'"{subject}"']
    if since_minutes is not None:
        since_date = datetime.now(timezone.utc) - timedelta(minutes=since_minutes)
        # IMAP SINCE has day granularity; use SINCE date then filter in Python
        parts += ["SINCE", since_date.strftime("%d-%b-%Y")]
    if not parts:
        parts = ["ALL"]
    return parts


def search_messages(
    sender: str | None = None,
    subject: str | None = None,
    since_minutes: int | None = 30,
    unseen_only: bool = False,
    mailbox: str = "INBOX",
    limit: int = 10,
) -> list[GmailMessage]:
    """Search Gmail inbox. Returns newest first."""
    conn = _connect()
    try:
        conn.select(mailbox)
        criteria = _build_search(sender, subject, since_minutes, unseen_only)
        status, data = conn.uid("SEARCH", None, *criteria)
        if status != "OK" or not data or not data[0]:
            return []
        uids = data[0].split()
        uids = uids[-limit * 3 :]  # fetch more, filter by minute-precision after
        uids.reverse()
        messages: list[GmailMessage] = []
        cutoff = (
            datetime.now(timezone.utc) - timedelta(minutes=since_minutes)
            if since_minutes is not None
            else None
        )
        for uid in uids:
            status, msg_data = conn.uid("FETCH", uid, "(RFC822)")
            if status != "OK" or not msg_data or not msg_data[0]:
                continue
            raw = msg_data[0][1]
            msg = email.message_from_bytes(raw)
            date_hdr = msg.get("Date", "")
            try:
                msg_date = email.utils.parsedate_to_datetime(date_hdr)
                if msg_date.tzinfo is None:
                    msg_date = msg_date.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                msg_date = datetime.now(timezone.utc)
            if cutoff and msg_date < cutoff:
                continue
            text_body, html_body = _extract_bodies(msg)
            messages.append(
                GmailMessage(
                    uid=uid.decode() if isinstance(uid, bytes) else str(uid),
                    subject=_decode_header(msg.get("Subject", "")),
                    sender=_decode_header(msg.get("From", "")),
                    date=msg_date,
                    body_text=text_body,
                    body_html=html_body,
                )
            )
            if len(messages) >= limit:
                break
        return messages
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def extract_code(
    text: str,
    regex: str = r"\b(\d{4,8})\b",
    keywords: Iterable[str] | None = (
        "code",
        "verification",
        "vérification",
        "confidentiel",
        "one-time",
        "otp",
        "pin",
    ),
) -> str | None:
    """Extract a numeric code from email body.

    Prefers matches near keywords like "code", "vérification", etc.
    Falls back to first match.
    """
    if not text:
        return None
    # Strip HTML tags if present
    text_clean = re.sub(r"<[^>]+>", " ", text)
    text_clean = re.sub(r"\s+", " ", text_clean)

    if keywords:
        _inner = regex.strip("\\b()")
        for kw in keywords:
            pattern = rf"{kw}[^0-9]{{0,40}}({_inner})"
            m = re.search(pattern, text_clean, re.IGNORECASE)
            if m:
                return m.group(1)
    m = re.search(regex, text_clean)
    return m.group(1) if m else None


def get_verification_code(
    sender: str,
    since_minutes: int = 10,
    subject: str | None = None,
) -> str | None:
    """Fetch the most recent verification code from `sender`.

    Returns None if nothing found.
    """
    msgs = search_messages(
        sender=sender,
        subject=subject,
        since_minutes=since_minutes,
        limit=5,
    )
    for m in msgs:
        code = extract_code(m.body_text) or extract_code(m.body_html)
        if code:
            logger.info(
                "gmail: extracted code %s from %s (%s)",
                code,
                m.sender,
                m.subject,
            )
            return code
    return None


def wait_for_code(
    sender: str,
    timeout_sec: int = 180,
    poll_interval_sec: int = 5,
    since_minutes: int = 5,
    subject: str | None = None,
) -> str | None:
    """Poll Gmail until a code arrives or timeout. Returns code or None."""
    deadline = time.time() + timeout_sec
    tried = 0
    while time.time() < deadline:
        tried += 1
        code = get_verification_code(sender, since_minutes=since_minutes, subject=subject)
        if code:
            return code
        time.sleep(poll_interval_sec)
    logger.warning("gmail: no code from %s after %d polls", sender, tried)
    return None


if __name__ == "__main__":
    # CLI usage: python -m services.gmail_reader <sender> [since_minutes]
    import sys

    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO)

    if len(sys.argv) < 2:
        print("Usage: python -m services.gmail_reader <sender> [since_minutes]")
        sys.exit(1)
    sender_arg = sys.argv[1]
    since = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    code = get_verification_code(sender_arg, since_minutes=since)
    if code:
        print(code)
    else:
        print("NO_CODE", file=sys.stderr)
        sys.exit(2)
