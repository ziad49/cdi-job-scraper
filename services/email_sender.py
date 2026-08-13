import html
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import config
from utils.logger import get_logger

log = get_logger(__name__)


def _build_html(stats: dict) -> str:
    source_stats = stats.get("sources", {})
    errors = stats.get("errors", [])
    total_brut = sum(source_stats.values())

    # Source rows
    source_rows = ""
    for name, count in source_stats.items():
        color = "#27ae60" if count > 0 else "#e74c3c"
        source_rows += f"""
        <tr>
            <td style="padding:8px;border-bottom:1px solid #eee">{html.escape(name)}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;text-align:center">
                <span style="color:{color};font-weight:bold">{count}</span>
            </td>
        </tr>"""

    # Error rows
    error_section = ""
    if errors:
        error_items = "".join(
            f"<li style='margin-bottom:4px'>{html.escape(e)}</li>" for e in errors
        )
        error_section = f"""
        <div style="margin-top:20px;padding:12px;background:#fef2f2;border-left:4px solid #e74c3c;border-radius:4px">
            <strong style="color:#e74c3c">Erreurs</strong>
            <ul style="margin:8px 0 0 0;padding-left:20px;color:#991b1b">{error_items}</ul>
        </div>"""

    inserted = stats.get("inserted_notion", 0)
    inserted_color = "#27ae60" if inserted > 0 else "#888"

    return f"""
    <html>
    <body style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;padding:20px">
        <h2 style="color:#2c3e50;margin-bottom:4px">Job Scraper - Rapport quotidien</h2>
        <p style="color:#888;margin-top:0">Durée: {stats.get("elapsed_seconds", 0)}s</p>

        <div style="background:#f0fdf4;border-left:4px solid #27ae60;padding:16px;border-radius:4px;margin-bottom:20px">
            <span style="font-size:28px;font-weight:bold;color:{inserted_color}">{inserted}</span>
            <span style="font-size:16px;color:#2c3e50"> offre(s) ajoutée(s) à Notion</span>
        </div>

        <table style="width:100%;border-collapse:collapse;margin-bottom:16px">
            <tr style="background:#f8f9fa">
                <td style="padding:8px;font-weight:bold">Total brut</td>
                <td style="padding:8px;text-align:center;font-weight:bold">{total_brut}</td>
            </tr>
            <tr>
                <td style="padding:8px;border-bottom:1px solid #eee">Après déduplication</td>
                <td style="padding:8px;border-bottom:1px solid #eee;text-align:center">{stats.get("unique_offers", 0)}</td>
            </tr>
            <tr>
                <td style="padding:8px;border-bottom:1px solid #eee">Pertinentes (score >= 55)</td>
                <td style="padding:8px;border-bottom:1px solid #eee;text-align:center">{stats.get("pertinent_offers", 0)}</td>
            </tr>
            <tr>
                <td style="padding:8px;border-bottom:1px solid #eee">Nouvelles (pas dans Notion)</td>
                <td style="padding:8px;border-bottom:1px solid #eee;text-align:center">{stats.get("new_offers", 0)}</td>
            </tr>
            <tr style="background:#f0fdf4">
                <td style="padding:8px;font-weight:bold">Insérées dans Notion</td>
                <td style="padding:8px;text-align:center;font-weight:bold;color:{inserted_color}">{inserted}</td>
            </tr>
        </table>

        <h3 style="color:#2c3e50;margin-bottom:8px">Par source</h3>
        <table style="width:100%;border-collapse:collapse">
            <thead>
                <tr style="background:#f8f9fa">
                    <th style="padding:8px;text-align:left">Source</th>
                    <th style="padding:8px;text-align:center">Offres</th>
                </tr>
            </thead>
            <tbody>{source_rows}</tbody>
        </table>

        {error_section}
    </body>
    </html>"""


def send_digest(stats: dict, dry_run: bool = False) -> bool:
    """Send summary email with pipeline stats."""
    inserted = stats.get("inserted_notion", 0)
    new = stats.get("new_offers", 0)
    errors = stats.get("errors", [])

    if inserted > 0:
        subject = f"[Job Scraper] {inserted} offre(s) ajoutée(s) à Notion"
    elif new == 0 and not errors:
        subject = "[Job Scraper] Aucune nouvelle offre aujourd'hui"
    elif errors:
        subject = f"[Job Scraper] {len(errors)} erreur(s) lors du scraping"
    else:
        subject = "[Job Scraper] Rapport quotidien"

    body = _build_html(stats)

    if dry_run:
        log.info(f"Email (dry-run): '{subject}' -> {config.EMAIL_TO}")
        return True

    # Try SendGrid first, then Gmail SMTP
    if config.SENDGRID_API_KEY:
        return _send_sendgrid(subject, body)
    elif config.GMAIL_APP_PASSWORD:
        return _send_gmail_smtp(subject, body)
    else:
        log.warning(
            "Email: aucun service email configuré (SENDGRID_API_KEY ou GMAIL_APP_PASSWORD)"
        )
        return False


def _send_gmail_smtp(subject: str, html: str) -> bool:
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = config.EMAIL_FROM
        msg["To"] = config.EMAIL_TO
        msg.attach(MIMEText(html, "html"))

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(config.EMAIL_FROM, config.GMAIL_APP_PASSWORD)
            server.sendmail(config.EMAIL_FROM, config.EMAIL_TO, msg.as_string())

        log.info(f"Email envoyé via Gmail SMTP à {config.EMAIL_TO}")
        return True
    except Exception as e:
        log.error(f"Email Gmail SMTP erreur: {e}")
        return False


def _send_sendgrid(subject: str, html: str) -> bool:
    try:
        import requests

        resp = requests.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={
                "Authorization": f"Bearer {config.SENDGRID_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "personalizations": [{"to": [{"email": config.EMAIL_TO}]}],
                "from": {"email": config.EMAIL_FROM},
                "subject": subject,
                "content": [{"type": "text/html", "value": html}],
            },
            timeout=30,
        )
        resp.raise_for_status()
        log.info(f"Email envoyé via SendGrid à {config.EMAIL_TO}")
        return True
    except Exception as e:
        log.error(f"Email SendGrid erreur: {e}")
        return False
