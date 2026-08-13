from models.job_offer import JobOffer
from utils.logger import log


def deduplicate_offers(
    offers: list[JobOffer], diagnostics: dict | None = None
) -> list[JobOffer]:
    """Remove duplicate offers based on URL and entreprise+poste+ville combo."""
    seen_urls: set[str] = set()
    seen_combos: set[str] = set()
    unique: list[JobOffer] = []

    for offer in offers:
        url_key = offer.dedup_key_url()
        combo_key = offer.dedup_key_combo()

        if url_key in seen_urls or combo_key in seen_combos:
            if diagnostics is not None:
                reason = "url" if url_key in seen_urls else "company_title_city"
                diagnostics[reason] = diagnostics.get(reason, 0) + 1
                diagnostics.setdefault("removed_offer_ids", set()).add(id(offer))
            continue

        seen_urls.add(url_key)
        seen_combos.add(combo_key)
        unique.append(offer)

    removed = len(offers) - len(unique)
    if removed > 0:
        log.info(f"Deduplication: {removed} doublons supprimés, {len(unique)} offres uniques")

    return unique
