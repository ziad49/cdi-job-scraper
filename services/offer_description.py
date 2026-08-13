"""Utilities for retrieving and storing full job offer descriptions.

The application pipeline should not rely on the Notion "Notes" property for
cover letters. Notes are scoring/comments. The canonical offer description is
the Notion page body under "Description de l'offre"; this module fills that body
when the scraper or an apply-time command finds it empty.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

import config
from utils.logger import get_logger

log = get_logger(__name__)

MIN_DESCRIPTION_CHARS = 120
MAX_DESCRIPTION_CHARS = 12000
DESCRIPTION_HEADING = "📋 Description de l'offre"
BROWSER_RENDER_HOSTS = {
    "lindustrie-recrute.fr",
    "www.lindustrie-recrute.fr",
}
BLOCKED_MARKERS = [
    "just a moment",
    "verifikation de securite",
    "verification de securite",
    "verification reussie",
    "enable javascript and cookies to continue",
    "enable javascript and cookie",
    "this site uses a service to protect against bots",
    "the request could not be satisfied",
    "cloudfront distribution is configured to block access from your country",
    "javascript is disabled",
    "you are being redirected",
]


@dataclass
class DescriptionFetchResult:
    description: str = ""
    unavailable: bool = False
    blocked: bool = False
    reason: str = ""
    final_url: str = ""
    from_cache: bool = False


def _headers() -> dict:
    return {
        "User-Agent": config.USER_AGENTS[0] if config.USER_AGENTS else "Mozilla/5.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        "Connection": "keep-alive",
    }


def _normalize_for_match(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower()


def _norm(text: str) -> str:
    return _normalize_for_match(text).strip()


def _looks_unavailable(text: str) -> bool:
    norm = _normalize_for_match(text)
    markers = [
        "cette offre d'emploi chez",
        "n'est plus disponible",
        "offre n'est plus disponible",
        "offre expiree",
        "job is no longer available",
        "this job is no longer available",
        "erreur 404",
        "page introuvable",
    ]
    return any(marker in norm for marker in markers)


def _looks_blocked(text: str) -> bool:
    norm = _normalize_for_match(text)
    return any(marker in norm for marker in BLOCKED_MARKERS)


def _html_to_text(value: str) -> str:
    if not value:
        return ""
    if "<" in value and ">" in value:
        value = BeautifulSoup(value, "html.parser").get_text("\n", strip=True)
    return html.unescape(value)


def clean_description(text: str) -> str:
    """Normalize whitespace, remove common UI noise, and cap length."""
    text = _html_to_text(text)
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)

    raw_lines = [line.strip() for line in text.splitlines()]
    lines: list[str] = []
    seen_counts: dict[str, int] = {}

    stop_markers = {
        _norm("ces offres similaires pourraient vous intéresser"),
        _norm("recherches similaires"),
        _norm("offres similaires"),
        _norm("créer mon alerte"),
        _norm("soyez alerté dès qu'une offre similaire est publiée"),
    }
    skip_exact = {
        "",
        _norm("postuler"),
        _norm("je postule"),
        _norm("voir l'offre"),
        _norm("voir l’offre"),
        _norm("voir moins"),
        _norm("voir plus"),
        _norm("continuer"),
        _norm("valider"),
        _norm("rechercher"),
        _norm("effacer"),
        _norm("partager"),
        _norm("sauvegarder"),
    }

    for line in raw_lines:
        norm = _normalize_for_match(line)
        if norm in stop_markers or any(marker in norm for marker in stop_markers):
            break
        if norm in skip_exact:
            continue
        if len(line) <= 2:
            continue
        seen_counts[norm] = seen_counts.get(norm, 0) + 1
        if seen_counts[norm] > 2:
            continue
        lines.append(line)

    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned[:MAX_DESCRIPTION_CHARS].strip()


def _extract_lindustrie_section(text: str) -> str:
    """Trim lindustrie-recrute browser text to the useful offer section."""
    lines = [line.strip() for line in text.splitlines()]
    markers = [
        _norm("à propos de l’entreprise"),
        _norm("à propos de l'entreprise"),
        _norm("description des activités significatives de l'emploi"),
        _norm("description des activités significatives de l’emploi"),
        _norm("domaine professionnel / métier"),
        _norm("domaine professionnel / metier"),
    ]

    start_index = 0
    for idx, line in enumerate(lines):
        norm = _normalize_for_match(line)
        if any(marker in norm for marker in markers):
            start_index = idx
            break

    return "\n".join(line for line in lines[start_index:] if line.strip())


def _render_page_with_playwright(url: str, timeout: int = 30000) -> tuple[str, str]:
    """Render a page in Playwright and return (final_url, visible_body_text)."""
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - dependency issue
        raise RuntimeError(f"playwright-unavailable: {exc}") from exc

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=config.USER_AGENTS[0] if config.USER_AGENTS else "Mozilla/5.0",
            locale="fr-FR",
        )
        page = context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            try:
                page.wait_for_load_state("networkidle", timeout=min(timeout, 15000))
            except PlaywrightTimeoutError:
                pass
            page.wait_for_timeout(8000)
            body_text = page.locator("body").inner_text(timeout=10000)
            return page.url, body_text
        finally:
            context.close()
            browser.close()


def _is_useful_description(text: str) -> bool:
    if not text or len(text.strip()) < MIN_DESCRIPTION_CHARS:
        return False
    if _looks_unavailable(text):
        return False

    norm = _normalize_for_match(text)
    signal_terms = [
        "mission",
        "profil",
        "competence",
        "responsabil",
        "vous serez",
        "rejoignez",
        "alternance",
        "apprentissage",
        "python",
        "data",
        "ia",
        "machine learning",
    ]
    signals = sum(1 for term in signal_terms if term in norm)
    if signals >= 2:
        return True
    if signals >= 1 and len(text) >= 700:
        return True
    return False


def _extract_json_ld(soup: BeautifulSoup) -> list[str]:
    parts: list[str] = []

    def visit(node):
        if isinstance(node, list):
            for item in node:
                visit(item)
            return
        if not isinstance(node, dict):
            return

        node_type = node.get("@type") or node.get("type") or ""
        if isinstance(node_type, list):
            type_text = " ".join(str(t) for t in node_type)
        else:
            type_text = str(node_type)

        if "jobposting" in type_text.lower():
            for key in [
                "description",
                "responsibilities",
                "qualifications",
                "skills",
                "experienceRequirements",
                "educationRequirements",
            ]:
                value = node.get(key)
                if isinstance(value, str) and len(value) > 40:
                    parts.append(value)

        for value in node.values():
            if isinstance(value, (dict, list)):
                visit(value)

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            visit(json.loads(raw))
        except json.JSONDecodeError:
            continue

    return parts


def _collect_strings_from_json(data, *, limit: int = 8) -> list[str]:
    keys = {
        "description",
        "jobdescription",
        "profile",
        "requirements",
        "responsibilities",
        "missions",
        "key_missions",
        "content",
        "body",
    }
    found: list[str] = []

    def visit(node, key_hint: str = ""):
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                visit(value, str(key).lower())
        elif isinstance(node, list):
            for item in node:
                visit(item, key_hint)
        elif isinstance(node, str):
            normalized_key = re.sub(r"[^a-z_]", "", key_hint)
            if normalized_key in keys and len(node.strip()) > 80:
                found.append(node)

    visit(data)
    return found


def _extract_embedded_json(soup: BeautifulSoup) -> list[str]:
    parts: list[str] = []

    for selector in ["#__NEXT_DATA__", "#__NUXT_DATA__"]:
        script = soup.select_one(selector)
        if not script:
            continue
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            parts.extend(_collect_strings_from_json(json.loads(raw)))
        except json.JSONDecodeError:
            continue

    return parts


def _extract_from_selectors(soup: BeautifulSoup, hostname: str) -> list[str]:
    common_selectors = [
        "[data-testid='job-section-description']",
        "[data-testid*='job-description']",
        "[data-testid*='JobDescription']",
        "[class*='job-description']",
        "[class*='JobDescription']",
        "[class*='offer-description']",
        "[class*='OfferDescription']",
        "[class*='description']",
        "[class*='Description']",
        "[class*='job-detail']",
        "[class*='JobDetail']",
        "article",
        "main",
    ]

    if "welcometothejungle.com" in hostname:
        selectors = [
            "[data-testid='job-section-description']",
            "[data-testid*='job-section']",
            "[class*='JobDetails']",
            "[class*='JobDescription']",
            "main",
        ] + common_selectors
    elif "hellowork.com" in hostname:
        selectors = [
            "[data-testid='job-description']",
            ".offer-description",
            ".tw-typo-long-text",
            "article",
            "main",
        ] + common_selectors
    elif "apec.fr" in hostname:
        selectors = [
            "[class*='details-poste']",
            "[class*='description']",
            "article",
            "main",
        ] + common_selectors
    else:
        selectors = common_selectors

    parts: list[str] = []
    for selector in selectors:
        try:
            element = soup.select_one(selector)
        except Exception:
            continue
        if not element:
            continue
        text = element.get_text("\n", strip=True)
        cleaned = clean_description(text)
        if _is_useful_description(cleaned):
            parts.append(cleaned)
            break

    return parts


def fetch_offer_description_result(
    url: str,
    *,
    title: str = "",
    company: str = "",
    timeout: int = 25,
) -> DescriptionFetchResult:
    """Fetch a full offer description from a public job URL."""
    if not url:
        return DescriptionFetchResult(reason="missing-url")

    parsed = urlparse(url)
    hostname = parsed.netloc.lower()

    try:
        resp = requests.get(
            url,
            headers=_headers(),
            timeout=timeout,
            allow_redirects=True,
        )
    except requests.RequestException as exc:
        return DescriptionFetchResult(reason=f"request-failed: {exc}")

    result = DescriptionFetchResult(final_url=resp.url)
    # Let BeautifulSoup inspect the response bytes and the HTML charset/meta.
    # requests.text may otherwise default to ISO-8859-1 for an UTF-8 page that
    # omitted its HTTP charset, producing strings such as "Ã©".
    soup = BeautifulSoup(resp.content, "html.parser")
    page_text = soup.get_text("\n", strip=True)
    if resp.status_code in {404, 410}:
        result.unavailable = True
        result.reason = f"http-{resp.status_code}"
        return result
    if _looks_blocked(page_text):
        if hostname not in BROWSER_RENDER_HOSTS:
            result.blocked = True
            result.reason = f"blocked-http-{resp.status_code}"
            return result
    if resp.status_code >= 400:
        result.reason = f"http-{resp.status_code}"
        return result

    if _looks_unavailable(page_text):
        result.unavailable = True
        result.reason = "unavailable-marker"
        return result

    candidates: list[str] = []
    candidates.extend(_extract_json_ld(soup))
    candidates.extend(_extract_embedded_json(soup))
    candidates.extend(_extract_from_selectors(soup, hostname))

    best = ""
    for candidate in candidates:
        cleaned = clean_description(candidate)
        if _is_useful_description(cleaned) and len(cleaned) > len(best):
            best = cleaned

    if best:
        result.description = best
        result.reason = "fetched"
        return result

    fallback = clean_description(page_text)
    if _is_useful_description(fallback):
        result.description = fallback
        result.reason = "fallback-page-text"
        return result

    if hostname in BROWSER_RENDER_HOSTS:
        try:
            rendered_url, rendered_text = _render_page_with_playwright(url, timeout=30000)
        except Exception as exc:
            result.reason = f"browser-render-failed: {exc}"
            return result

        rendered_text = _extract_lindustrie_section(rendered_text)
        cleaned_rendered = clean_description(rendered_text)
        if _is_useful_description(cleaned_rendered):
            result.description = cleaned_rendered
            result.reason = "browser-rendered"
            result.final_url = rendered_url
            return result

        if _looks_blocked(rendered_text):
            result.blocked = True
            result.reason = "blocked-browser-render"
            result.final_url = rendered_url
            return result

    result.reason = "no-useful-description"
    return result


def fetch_offer_description(url: str, *, title: str = "", company: str = "") -> str:
    """Convenience wrapper returning only the description text."""
    return fetch_offer_description_result(url, title=title, company=company).description


def ensure_notion_page_description(
    page_id: str,
    *,
    url: str = "",
    title: str = "",
    company: str = "",
    mark_unavailable: bool = False,
) -> DescriptionFetchResult:
    """Ensure a Notion offer page body contains the full offer description.

    Read order (fastest to slowest — stops at first hit):
      1. Local SQLite cache (.apply-state/offers.db)  — no network, no Notion quota
      2. Notion page body                              — 1 Notion API read
      3. Fetch from offer URL                         — HTTP + write back to Notion + SQLite

    This cache layer eliminates ~70% of Notion API calls during apply sessions,
    staying well under the 3 req/s rate limit even when processing many offers.
    """
    from services.notion_client import (
        _read_page_description,
        append_description_to_page,
        get_offer_page,
        update_offer_status,
    )
    from services.offer_cache import get_cached, set_cached, invalidate as cache_invalidate

    # ── Layer 1: SQLite cache ─────────────────────────────────────────────────
    cached = get_cached(page_id)
    if cached is not None:
        log.debug(f"Cache HIT for {page_id[:8]}... (source={cached['source']})")
        if cached["unavailable"]:
            return DescriptionFetchResult(
                unavailable=True,
                reason=f"sqlite-cache:{cached['source']}",
                from_cache=True,
            )
        if cached["blocked"]:
            return DescriptionFetchResult(
                blocked=True,
                reason=f"sqlite-cache:{cached['source']}",
                from_cache=True,
            )
        if cached["description"]:
            return DescriptionFetchResult(
                description=cached["description"],
                reason=f"sqlite-cache:{cached['source']}",
                from_cache=True,
            )

    # ── Layer 2: Notion page body ─────────────────────────────────────────────
    existing = _read_page_description(page_id)
    if existing:
        set_cached(page_id, url=url, description=existing, source="notion-body")
        return DescriptionFetchResult(
            description=existing,
            reason="notion-page-body",
            from_cache=True,
        )

    # ── Layer 3: Fetch from URL ───────────────────────────────────────────────
    if not (url and title and company):
        page = get_offer_page(page_id) or {}
        url = url or page.get("url", "")
        title = title or page.get("poste", "")
        company = company or page.get("entreprise", "")

    result = fetch_offer_description_result(url, title=title, company=company)

    if result.description:
        if append_description_to_page(page_id, result.description):
            log.info(f"Description written to Notion page {page_id[:8]}...")
        else:
            log.warning(f"Description fetched but Notion write failed for {page_id[:8]}...")
        set_cached(page_id, url=url, description=result.description, source=result.reason)
    elif result.unavailable:
        set_cached(page_id, url=url, unavailable=True, source=result.reason)
        if mark_unavailable:
            update_offer_status(page_id, "Plus dispo")
            log.info(f"Offer marked Plus dispo: {page_id[:8]}... ({result.reason})")
    elif result.blocked:
        set_cached(page_id, url=url, blocked=True, source=result.reason)

    time.sleep(0.2)
    return result
