"""Extractor — Gemini Flash extrait les offres d'alternance IA/Data depuis le HTML.

Input  : pages HTML stockées en .tmp/direct_html/<company_key>/*.html
Output : 0..N offres insérées dans la table `offers` (ou skipped si rien)

Stratégie économique :
    - Concatène TOUTES les pages d'une entreprise en un seul prompt (cap 50k chars)
    - 1 appel Gemini Flash par entreprise (pas par page)
    - Réponse JSON strict (ou "AUCUNE")

Filtre côté Python avant insert :
    - garde uniquement type contrat alternance/apprentissage/professionnalisation
    - garde uniquement domaine IA/Data/ML/Dev (refus marketing/RH/finance)
    - skip si une URL similaire est déjà dans Notion (cross-platform dedup)
"""
from __future__ import annotations
import json
import os
import re
from pathlib import Path
from typing import Optional

from bs4 import BeautifulSoup
from dotenv import load_dotenv
load_dotenv()  # AVANT import config (config lit env à l'import)

from google import genai
from google.genai.types import GenerateContentConfig

import config
from utils.logger import get_logger
from .state import (Company, companies_in_phase, set_phase, add_offer, init_db)

log = get_logger(__name__)

HTML_DIR = Path(__file__).resolve().parent.parent.parent / ".tmp" / "direct_html"
MAX_CONTENT_CHARS = 50_000
# flash-lite a quota free 200 RPD vs 20 pour flash → meilleur pour batch
GEMINI_MODEL = os.environ.get("GEMINI_DIRECT_MODEL", "gemini-2.5-flash-lite")
MAX_RETRIES = 3

EXTRACT_PROMPT = """Tu es un extracteur d'offres d'emploi en alternance IA/Data Science pour 2026-2027.

Voici le HTML (texte extrait) de pages "Carrières" / "Recrutement" d'une entreprise française.
Entreprise : {company_name}
Ville siège : {company_ville}

À partir de ce contenu, identifie UNIQUEMENT les offres d'alternance/apprentissage qui correspondent à :
- Type contrat : Alternance OU Contrat d'apprentissage OU Contrat de professionnalisation
- Domaine : Intelligence Artificielle, Data Science, Machine Learning, Deep Learning, NLP, MLOps, Data Engineering, Data Analyst, Computer Vision, IA Générative, LLM, ou Développement logiciel avec composante IA forte

EXCLUS :
- Stages, CDI, CDD non-alternance
- Postes marketing, commerciaux, RH, finance, support, design pur
- Cybersécurité pure sans IA
- Postes hardware/électronique pur

Si tu trouves UNE OU PLUSIEURS offres pertinentes, réponds en JSON strict :
{{
  "offers": [
    {{
      "titre": "intitulé exact tel que sur la page",
      "ville": "ville du poste si précisée, sinon ville siège",
      "url": "URL spécifique de l'offre si présente dans le HTML, sinon URL de la page",
      "apply_method": "form" | "email:adresse@x" | "lien:https://...",
      "description": "résumé en 1-3 phrases du poste et des compétences clés"
    }}
  ]
}}

Si aucune offre pertinente n'est trouvée, réponds EXACTEMENT : AUCUNE

PAGES CRAWLÉES :
{pages_text}
"""


def _client() -> genai.Client:
    api_key = (config.GEMINI_API_KEY or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY manquant")
    return genai.Client(api_key=api_key)


def _html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(("script", "style", "noscript", "svg")):
        tag.decompose()
    txt = soup.get_text("\n", strip=True)
    # condense les whitespace
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt


def _safe_dirname(key: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", key)


def _load_pages(company_key: str) -> list[tuple[str, str]]:
    """Renvoie (url, text) pour chaque HTML enregistré."""
    d = HTML_DIR / _safe_dirname(company_key)
    if not d.exists():
        return []
    out: list[tuple[str, str]] = []
    for f in sorted(d.glob("*.html")):
        raw = f.read_text(encoding="utf-8", errors="ignore")
        # Récupère l'URL en commentaire de tête
        m = re.match(r"<!--\s*SRC:\s*(\S+)\s*-->", raw)
        url = m.group(1) if m else f"file://{f}"
        html = raw[m.end():] if m else raw
        out.append((url, _html_to_text(html)))
    return out


def _pack_pages(pages: list[tuple[str, str]], cap: int) -> str:
    parts: list[str] = []
    remaining = cap
    for url, text in pages:
        head = f"\n\n=== PAGE: {url} ===\n"
        budget = remaining - len(head)
        if budget <= 200: break
        snippet = text[:budget]
        parts.append(head + snippet)
        remaining -= len(head) + len(snippet)
        if remaining <= 200: break
    return "".join(parts)


def _parse_response(raw: str) -> list[dict]:
    raw = raw.strip()
    if raw.upper().startswith("AUCUNE"):
        return []
    # Parfois Gemini retourne du markdown ```json ... ```
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return []
    try:
        payload = json.loads(m.group(0))
    except Exception:
        return []
    offers = payload.get("offers") or []
    return offers if isinstance(offers, list) else []


class GeminiQuotaError(RuntimeError):
    """Quota Gemini épuisé (429) — interruption propre du batch."""


def _gemini_call(client: genai.Client, prompt: str) -> str:
    import time
    last_err: Optional[Exception] = None
    for attempt in range(MAX_RETRIES):
        try:
            resp = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=GenerateContentConfig(temperature=0.1, max_output_tokens=4096),
            )
            return (resp.text or "").strip()
        except Exception as e:
            msg = str(e)
            last_err = e
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                # Respecte retryDelay si présent dans le payload, sinon backoff exponentiel
                import re
                m = re.search(r"retry in (\d+)", msg)
                wait = int(m.group(1)) if m else 5 * (attempt + 1)
                if attempt == MAX_RETRIES - 1:
                    raise GeminiQuotaError(f"Quota épuisé après {MAX_RETRIES} retries: {msg[:200]}")
                log.info(f"  429, retry in {wait}s ({attempt+1}/{MAX_RETRIES})")
                time.sleep(min(wait, 60))
                continue
            # autres erreurs : raise immédiatement
            raise
    raise last_err or RuntimeError("unknown")


def extract_one(client: genai.Client, co: Company) -> tuple[int, list[dict]]:
    pages = _load_pages(co.key)
    if not pages:
        return 0, []
    prompt = EXTRACT_PROMPT.format(
        company_name=co.name,
        company_ville=co.ville or "",
        pages_text=_pack_pages(pages, MAX_CONTENT_CHARS),
    )
    raw = _gemini_call(client, prompt)  # peut raise GeminiQuotaError → on stoppe le batch
    offers = _parse_response(raw)
    n_inserted = 0
    for o in offers:
        titre = (o.get("titre") or "").strip()
        if not titre: continue
        url = (o.get("url") or co.careers_url or "").strip()
        ville = (o.get("ville") or co.ville or "").strip()
        desc = (o.get("description") or "").strip()
        apply_m = (o.get("apply_method") or "form").strip()
        if add_offer(co.key, titre, ville, desc, url, apply_m, raw_extract=o):
            n_inserted += 1
    return n_inserted, offers


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="extract")
    p.add_argument("--limit", type=int, default=200)
    args = p.parse_args(argv)

    init_db()
    todo = companies_in_phase("crawled", limit=args.limit)
    if not todo:
        log.info("rien à extraire (phase=crawled vide).")
        return 0

    client = _client()
    n_offers_total = 0
    n_companies_with_offers = 0
    n_processed = 0
    for co in todo:
        try:
            n_inserted, raw = extract_one(client, co)
        except GeminiQuotaError as e:
            log.warning(f"Quota Gemini épuisé sur {co.name} — arrêt propre, reprise au prochain run")
            log.warning(str(e)[:200])
            break  # ces entreprises restent en phase=crawled, seront re-tentées demain
        except Exception as e:
            set_phase(co.key, "errored", error=f"extract: {e}")
            continue
        if n_inserted:
            n_offers_total += n_inserted
            n_companies_with_offers += 1
            log.info(f"  OK {co.name}: +{n_inserted} offre(s)")
        set_phase(co.key, "extracted", extra={"gemini_raw_count": len(raw)})
        n_processed += 1

    log.info(f"Done. processed={n_processed}/{len(todo)}, with_offers={n_companies_with_offers}, total_offers={n_offers_total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
