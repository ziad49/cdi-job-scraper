import time
import unicodedata

import requests

import config
from services.offer_description import DESCRIPTION_HEADING
from models.job_offer import JobOffer
from utils.logger import get_logger
from utils.string_utils import normalize_company, normalize_title, normalize_text

log = get_logger(__name__)

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
NOTION_CHILD_BATCH_SIZE = 50


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {config.NOTION_API_KEY}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def _sanitize_notion_text(text: str) -> str:
    if not text:
        return ""

    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u2028", "\n").replace("\u2029", "\n")
    text = text.replace("\u00a0", " ")

    cleaned = []
    for ch in text:
        if ch in {"\n", "\t"}:
            cleaned.append(ch)
            continue
        if unicodedata.category(ch).startswith("C"):
            continue
        cleaned.append(ch)
    return "".join(cleaned)


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _chunk_for_notion(text: str, limit: int = 2000) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_units = 0

    for ch in text:
        ch_units = _utf16_length(ch)
        if current and current_units + ch_units > limit:
            chunks.append("".join(current))
            current = [ch]
            current_units = ch_units
        else:
            current.append(ch)
            current_units += ch_units

    if current:
        chunks.append("".join(current))

    return chunks


def _description_to_blocks(description: str) -> list[dict]:
    """Convert offer description text to Notion block children (heading + paragraphs).

    Notion API limits each rich_text segment to 2000 chars, so we split into paragraphs.
    """
    description = _sanitize_notion_text(description)
    blocks = [
        {
            "object": "block",
            "type": "heading_2",
            "heading_2": {
                "rich_text": [{"type": "text", "text": {"content": DESCRIPTION_HEADING}}]
            },
        }
    ]

    # Split by double newlines for natural paragraphs, fallback to 2000-char chunks
    paragraphs = [p.strip() for p in description.split("\n\n") if p.strip()]
    if not paragraphs:
        paragraphs = [description.strip()]

    for para in paragraphs:
        # Notion limits each text segment to 2000 UTF-16 code units.
        for chunk in _chunk_for_notion(para, 2000):
            blocks.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [{"type": "text", "text": {"content": chunk}}]
                },
            })

    return blocks


def _read_page_description(page_id: str) -> str:
    """Read the offer description from the page body blocks.

    Looks for the '📋 Description de l'offre' heading and reads all paragraphs after it.
    """
    url = f"{NOTION_API_BASE}/blocks/{page_id}/children"
    in_description = False
    parts = []

    has_more = True
    start_cursor = None
    while has_more:
        params = {"page_size": 100}
        if start_cursor:
            params["start_cursor"] = start_cursor

        try:
            resp = requests.get(url, headers=_headers(), params=params, timeout=30)
            resp.raise_for_status()
        except requests.RequestException:
            return ""

        data = resp.json()
        blocks = data.get("results", [])

        for block in blocks:
            btype = block.get("type", "")

            # Start capturing after our heading marker
            if btype == "heading_2":
                texts = block.get("heading_2", {}).get("rich_text", [])
                heading_text = "".join(t.get("plain_text", "") for t in texts)
                if DESCRIPTION_HEADING in heading_text:
                    in_description = True
                    continue
                elif in_description:
                    # Another heading → stop capturing
                    return "\n\n".join(parts)

            if in_description and btype == "paragraph":
                texts = block.get("paragraph", {}).get("rich_text", [])
                text = "".join(t.get("plain_text", "") for t in texts)
                if text.strip():
                    parts.append(text.strip())

        has_more = data.get("has_more", False)
        start_cursor = data.get("next_cursor")

    return "\n\n".join(parts)


def _map_type_contrat(type_contrat: str) -> str:
    lower = (type_contrat or "").lower()

    if "cdi" in lower or "durée indéterminée" in lower or "duree indeterminee" in lower:
        return "CDI"

    if "cdd" in lower or "durée déterminée" in lower or "duree determinee" in lower:
        return "CDD"

    if "apprentissage" in lower:
        return "Contrat d'apprentissage"

    if "professionnalisation" in lower:
        return "Contrat de professionnalisation"

    if "alternance" in lower or "alternant" in lower or "apprenti" in lower:
        return "Alternance"

    return type_contrat or "Non précisé"


def query_existing_offers(database_id: str | None = None) -> tuple[set[str], set[str]]:
    """Query all existing offers from Notion. Returns (set of urls, set of combo keys).

    By default scans BOTH the staging (pipeline) and archive databases so the
    deduplication catches offers that already exist in either place.
    """
    existing_urls: set[str] = set()
    existing_combos: set[str] = set()

    if database_id:
        db_ids = [database_id]
    else:
        db_ids = [config.NOTION_PIPELINE_DB_ID]
        if config.NOTION_DATABASE_ID and config.NOTION_DATABASE_ID != config.NOTION_PIPELINE_DB_ID:
            db_ids.append(config.NOTION_DATABASE_ID)

    for db_id in db_ids:
        urls, combos = _query_existing_offers_one(db_id)
        existing_urls.update(urls)
        existing_combos.update(combos)

    log.info(
        f"Notion: {len(existing_urls)} URLs existantes, {len(existing_combos)} combos existantes "
        f"(scanné {len(db_ids)} DB)"
    )
    return existing_urls, existing_combos


def _query_existing_offers_one(database_id: str) -> tuple[set[str], set[str]]:
    """Inner: scan one Notion DB and return (urls, combo keys)."""
    existing_urls: set[str] = set()
    existing_combos: set[str] = set()

    url = f"{NOTION_API_BASE}/databases/{database_id}/query"
    has_more = True
    start_cursor = None

    while has_more:
        body: dict = {"page_size": 100}
        if start_cursor:
            body["start_cursor"] = start_cursor

        resp = requests.post(url, headers=_headers(), json=body, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        for page in data.get("results", []):
            props = page.get("properties", {})

            # Extract URL
            link_prop = props.get("Link", {})
            if link_prop.get("url"):
                existing_urls.add(link_prop["url"].strip().rstrip("/").lower())

            # Extract combo key
            entreprise = ""
            titre = ""
            ville = ""

            ent_prop = props.get("Entreprise", {})
            if ent_prop.get("title"):
                entreprise = "".join(
                    t.get("plain_text", "") for t in ent_prop["title"]
                ).strip()

            poste_prop = props.get("Poste", {})
            if poste_prop.get("rich_text"):
                titre = "".join(
                    t.get("plain_text", "") for t in poste_prop["rich_text"]
                ).strip()

            ville_prop = props.get("Ville", {})
            if ville_prop.get("rich_text"):
                ville = "".join(
                    t.get("plain_text", "") for t in ville_prop["rich_text"]
                ).strip()

            if entreprise and titre:
                norm_ent = normalize_company(entreprise)
                norm_titre = normalize_title(titre)
                norm_ville = normalize_text(ville)
                existing_combos.add(f"{norm_ent}|{norm_titre}|{norm_ville}")

        has_more = data.get("has_more", False)
        start_cursor = data.get("next_cursor")

    return existing_urls, existing_combos


def filter_new_offers(
    offers: list[JobOffer],
    existing_urls: set[str],
    existing_combos: set[str],
    diagnostics: dict | None = None,
) -> list[JobOffer]:
    """Filter out offers déjà dans Notion OU déjà postulées récemment (tracker SQLite).

    Renforcé 2026-05-23 : on utilise is_applied_recently() qui matche aussi sur
    (entreprise + titre + ville) normalisés et applique un cooldown de
    APPLY_COOLDOWN_DAYS jours (défaut 30j). Catche les offres repostées par un
    autre site avec une URL différente.
    """
    from services.applied_tracker import is_applied, is_applied_recently  # local import to avoid cycle

    new_offers = []
    url_duplicates = 0
    combo_duplicates = 0
    applied_duplicates = 0
    applied_recently_combo = 0

    for offer in offers:
        if offer.dedup_key_url() in existing_urls:
            url_duplicates += 1
            if diagnostics is not None:
                diagnostics.setdefault("reason_by_offer", {})[id(offer)] = "notion_url"
            continue
        if offer.dedup_key_combo() in existing_combos:
            combo_duplicates += 1
            if diagnostics is not None:
                diagnostics.setdefault("reason_by_offer", {})[id(offer)] = "notion_company_title_city"
            continue
        # Cross-check applied_tracker (exact URL match)
        if is_applied(offer.url, offer.entreprise):
            applied_duplicates += 1
            if diagnostics is not None:
                diagnostics.setdefault("reason_by_offer", {})[id(offer)] = "local_applied_url"
            continue
        # Cross-check étendu : même (entreprise+titre+ville) postulé dans les N derniers jours
        recent = is_applied_recently(offer.url, offer.entreprise, offer.titre, offer.ville)
        if recent:
            applied_recently_combo += 1
            if diagnostics is not None:
                diagnostics.setdefault("reason_by_offer", {})[id(offer)] = "local_applied_recently"
            continue
        new_offers.append(offer)

    total_skipped = url_duplicates + combo_duplicates + applied_duplicates + applied_recently_combo
    if total_skipped > 0:
        log.info(
            f"Notion dedup: {total_skipped} offres ignorées "
            f"({url_duplicates} URL Notion, {combo_duplicates} combo Notion, "
            f"{applied_duplicates} déjà postulées URL, "
            f"{applied_recently_combo} déjà postulées récemment même entreprise+poste+ville)"
        )

    log.info(f"Notion: {len(new_offers)} nouvelles offres à traiter")
    return new_offers


def query_offers(
    status: str | None = "À postuler",
    *,
    include_description: bool = False,
    database_id: str | None = None,
) -> list[dict]:
    """Query offers with an optional status filter.

    Returns list of {page_id, url, entreprise, poste, ville, database_id, description}.
    Set include_description=True to read the full description from the page body
    (slower — 1 extra API call per page).
    By default queries the PIPELINE_DB ("À postuler" staging).
    """
    results = []
    db_id = database_id or config.NOTION_PIPELINE_DB_ID
    url = f"{NOTION_API_BASE}/databases/{db_id}/query"
    has_more = True
    start_cursor = None

    while has_more:
        body: dict = {
            "page_size": 100,
            "sorts": [
                {"timestamp": "created_time", "direction": "descending"},
            ],
        }
        if status is not None:
            body["filter"] = {
                "property": "Statut",
                "select": {"equals": status},
            }
        if start_cursor:
            body["start_cursor"] = start_cursor

        resp = requests.post(url, headers=_headers(), json=body, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        for page in data.get("results", []):
            props = page.get("properties", {})
            link_url = (props.get("Link") or {}).get("url", "")
            entreprise = ""
            poste = ""
            ville = ""
            ent_prop = props.get("Entreprise", {})
            if ent_prop.get("title"):
                entreprise = "".join(t.get("plain_text", "") for t in ent_prop["title"]).strip()
            poste_prop = props.get("Poste", {})
            if poste_prop.get("rich_text"):
                poste = "".join(t.get("plain_text", "") for t in poste_prop["rich_text"]).strip()
            ville_prop = props.get("Ville", {})
            if ville_prop.get("rich_text"):
                ville = "".join(t.get("plain_text", "") for t in ville_prop["rich_text"]).strip()

            if link_url:
                entry = {
                    "page_id": page["id"],
                    "url": link_url,
                    "entreprise": entreprise,
                    "poste": poste,
                    "ville": ville,
                    "database_id": db_id,
                }
                if include_description:
                    entry["description"] = _read_page_description(page["id"])
                results.append(entry)

        has_more = data.get("has_more", False)
        start_cursor = data.get("next_cursor")

    if status is None:
        log.info(f"Notion: {len(results)} offres dans toute la base")
    else:
        log.info(f"Notion: {len(results)} offres avec statut '{status}'")
    return results


def query_offers_by_status(
    status: str,
    *,
    include_description: bool = False,
    database_id: str | None = None,
) -> list[dict]:
    """Query offers with a given status (default DB: PIPELINE_DB)."""
    return query_offers(status, include_description=include_description, database_id=database_id)


def query_all_offers(*, include_description: bool = False, database_id: str | None = None) -> list[dict]:
    """Query all offers in the database, regardless of status."""
    return query_offers(None, include_description=include_description, database_id=database_id)


def query_archive(status: str | None = None, *, include_description: bool = False) -> list[dict]:
    """Query offers from the ARCHIVE database (postulées et plus)."""
    return query_offers(status, include_description=include_description,
                        database_id=config.NOTION_DATABASE_ID)


def get_offer_page(page_id: str, *, include_description: bool = False) -> dict | None:
    """Fetch one Notion offer page and return normalized application fields."""
    url = f"{NOTION_API_BASE}/pages/{page_id}"
    try:
        resp = requests.get(url, headers=_headers(), timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        log.error(f"Notion: Erreur lecture page {page_id}: {e}")
        return None

    page = resp.json()
    props = page.get("properties", {})

    link_url = (props.get("Link") or {}).get("url", "")
    entreprise = ""
    poste = ""
    ville = ""
    statut = ""
    notes = ""
    contact = ""

    ent_prop = props.get("Entreprise", {})
    if ent_prop.get("title"):
        entreprise = "".join(t.get("plain_text", "") for t in ent_prop["title"]).strip()

    poste_prop = props.get("Poste", {})
    if poste_prop.get("rich_text"):
        poste = "".join(t.get("plain_text", "") for t in poste_prop["rich_text"]).strip()

    ville_prop = props.get("Ville", {})
    if ville_prop.get("rich_text"):
        ville = "".join(t.get("plain_text", "") for t in ville_prop["rich_text"]).strip()

    statut_prop = props.get("Statut", {})
    if statut_prop.get("select"):
        statut = statut_prop["select"].get("name", "")

    notes_prop = props.get("Notes", {})
    if notes_prop.get("rich_text"):
        notes = "".join(t.get("plain_text", "") for t in notes_prop["rich_text"]).strip()

    contact_prop = props.get("Contact", {})
    if contact_prop.get("rich_text"):
        contact = "".join(t.get("plain_text", "") for t in contact_prop["rich_text"]).strip()

    entry = {
        "page_id": page.get("id", page_id),
        "url": link_url,
        "entreprise": entreprise,
        "poste": poste,
        "ville": ville,
        "statut": statut,
        "notes": notes,
        "contact": contact,
    }
    if include_description:
        entry["description"] = _read_page_description(page_id)
    return entry


def update_offer_status(page_id: str, new_status: str) -> bool:
    """Update the status of a Notion page."""
    url = f"{NOTION_API_BASE}/pages/{page_id}"
    body = {
        "properties": {
            "Statut": {"select": {"name": new_status}},
        }
    }
    try:
        resp = requests.patch(url, headers=_headers(), json=body, timeout=30)
        resp.raise_for_status()
        return True
    except requests.RequestException as e:
        log.error(f"Notion: Erreur mise à jour statut page {page_id}: {e}")
        return False


def _log_notion_append_error(page_id: str, error: requests.RequestException, batch_size: int) -> None:
    response = getattr(error, "response", None)
    details = str(error)
    if response is not None:
        response_text = (getattr(response, "text", "") or "").strip()
        if response_text:
            details = f"{details} | response={response_text[:400]}"
    log.error(
        "Notion: Failed to append description to %s (batch=%s): %s",
        page_id,
        batch_size,
        details,
    )


def _append_blocks_batch(page_id: str, blocks: list[dict]) -> None:
    url = f"{NOTION_API_BASE}/blocks/{page_id}/children"
    resp = requests.patch(url, headers=_headers(), json={"children": blocks}, timeout=30)
    resp.raise_for_status()


def _append_blocks_with_fallback(page_id: str, blocks: list[dict]) -> bool:
    if not blocks:
        return True

    try:
        _append_blocks_batch(page_id, blocks)
        return True
    except requests.RequestException as error:
        if len(blocks) == 1:
            _log_notion_append_error(page_id, error, len(blocks))
            return False

        mid = max(1, len(blocks) // 2)
        return _append_blocks_with_fallback(page_id, blocks[:mid]) and _append_blocks_with_fallback(
            page_id,
            blocks[mid:],
        )


def append_description_to_page(page_id: str, description: str) -> bool:
    """Append the full offer description as body blocks to an existing Notion page.

    Skips if the page already has a '📋 Description de l'offre' heading.
    """
    # Check if description already exists
    existing = _read_page_description(page_id)
    if existing:
        log.info(f"Notion: page {page_id[:8]}... already has description, skipping")
        return True

    blocks = _description_to_blocks(description)
    try:
        for start in range(0, len(blocks), NOTION_CHILD_BATCH_SIZE):
            batch = blocks[start:start + NOTION_CHILD_BATCH_SIZE]
            if not _append_blocks_with_fallback(page_id, batch):
                return False
        return True
    except requests.RequestException as e:
        _log_notion_append_error(page_id, e, len(blocks))
        return False


def insert_offer(offer: JobOffer) -> bool:
    """Insert a single offer into Notion."""
    url = f"{NOTION_API_BASE}/pages"

    notes = ""
    if offer.resume_gemini:
        notes += offer.resume_gemini
    if offer.score_final is not None:
        notes += f"\n\nScore final: {offer.score_final}/100 (Gemini: {offer.score_gemini})"
    elif offer.score_gemini is not None:
        notes += f"\n\nScore: {offer.score_gemini}/100"
    if offer.raison_score:
        notes += f"\nRaison: {offer.raison_score}"

    # Pipeline DB → Date = date du scraping (aujourd'hui)
    # La date de publication source (offer.date_creation) est conservée dans Notes
    # via le résumé Gemini si nécessaire, pas dans la colonne Date.
    from datetime import date as _date_cls
    date_value = _date_cls.today().isoformat()

    # Estime la taille d'entreprise pour le bucket "Taille entreprise"
    # → utilisé en autonomie apply pour choisir CV ATS vs CV visuel
    from services.company_size_filter import estimate_company_size
    size, _reason = estimate_company_size(offer.entreprise or "", offer.description or "")
    if size is None:
        taille_bucket = "Inconnue"
    elif size > 5000:
        taille_bucket = "Grande"      # CV ATS
    elif size >= 1000:
        taille_bucket = "ETI"         # CV ATS
    elif size >= 100:
        taille_bucket = "PME"         # CV visuel
    else:
        taille_bucket = "Startup"     # CV visuel

    properties = {
        "Entreprise": {"title": [{"text": {"content": offer.entreprise[:2000]}}]},
        "Poste": {"rich_text": [{"text": {"content": offer.titre[:2000]}}]},
        "Statut": {"select": {"name": "À postuler"}},
        "Link": {"url": offer.url},
        "Ville": {"rich_text": [{"text": {"content": offer.ville[:2000]}}]},
        "Type de contrat": {"select": {"name": _map_type_contrat(offer.type_contrat)}},
        "Date": {"date": {"start": date_value}},
        "Taille entreprise": {"select": {"name": taille_bucket}},
    }

    if notes.strip():
        properties["Notes"] = {
            "rich_text": [{"text": {"content": notes.strip()[:2000]}}]
        }

    if offer.contact:
        properties["Contact"] = {
            "rich_text": [{"text": {"content": offer.contact[:2000]}}]
        }

    # Toutes les nouvelles offres scrapées atterrissent dans la DB Pipeline.
    # La DB d'archive (NOTION_DATABASE_ID) ne reçoit QUE les pages déplacées
    # après une candidature postulée (voir services.notion_move).
    body = {
        "parent": {"database_id": config.NOTION_PIPELINE_DB_ID},
        "properties": properties,
    }

    # Add description as page body content (no 2000 char limit)
    if offer.description and offer.description.strip():
        body["children"] = _description_to_blocks(offer.description)

    try:
        resp = requests.post(url, headers=_headers(), json=body, timeout=30)
        resp.raise_for_status()
        page_id = resp.json().get("id", "")
        log.info(f"Notion: Inséré '{offer.entreprise} - {offer.titre}'")

        return True
    except requests.RequestException as e:
        log.error(f"Notion: Erreur insertion '{offer.entreprise} - {offer.titre}': {e}")

        if getattr(e, "response", None) is not None:
            print("\n===== NOTION RESPONSE =====")
            print(e.response.text)
            print("===========================\n")

        return False


def insert_offers(offers: list[JobOffer], diagnostics: dict | None = None) -> int:
    """Insert multiple offers into Notion. Returns count of successfully inserted."""
    inserted = 0
    for i, offer in enumerate(offers):
        if insert_offer(offer):
            inserted += 1
            if diagnostics is not None:
                diagnostics.setdefault("inserted_offer_ids", set()).add(id(offer))
        elif diagnostics is not None:
            diagnostics.setdefault("failed_offer_ids", set()).add(id(offer))
        if i < len(offers) - 1:
            time.sleep(0.35)  # Notion rate limit: ~3 req/s
    log.info(f"Notion: {inserted}/{len(offers)} offres insérées avec succès")
    return inserted
