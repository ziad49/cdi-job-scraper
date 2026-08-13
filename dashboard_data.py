"""
Fetches all offers from Notion and exports to dashboard_data.json with geocoded cities.
Usage: python dashboard_data.py
"""

import json
import os
import re
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Load .env for local dev
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import config

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# Cache file for geocoding results (avoid re-geocoding same cities)
GEO_CACHE_FILE = os.path.join(os.path.dirname(__file__), "geo_cache.json")


def _headers():
    return {
        "Authorization": f"Bearer {config.NOTION_API_KEY}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def _get_text(prop, prop_type):
    """Extract text from a Notion property."""
    if prop_type == "title":
        return "".join(t.get("plain_text", "") for t in prop.get("title", [])).strip()
    if prop_type == "rich_text":
        return "".join(t.get("plain_text", "") for t in prop.get("rich_text", [])).strip()
    if prop_type == "url":
        return prop.get("url", "") or ""
    if prop_type == "select":
        sel = prop.get("select")
        return sel.get("name", "") if sel else ""
    if prop_type == "status":
        st = prop.get("status")
        return st.get("name", "") if st else ""
    if prop_type == "date":
        d = prop.get("date")
        return d.get("start", "") if d else ""
    return ""


def fetch_all_offers():
    """Fetch all offers from Notion database."""
    offers = []
    url = f"{NOTION_API_BASE}/databases/{config.NOTION_DATABASE_ID}/query"
    has_more = True
    start_cursor = None

    while has_more:
        body = {"page_size": 100}
        if start_cursor:
            body["start_cursor"] = start_cursor

        resp = requests.post(url, headers=_headers(), json=body, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        for page in data.get("results", []):
            props = page.get("properties", {})
            created = page.get("created_time", "")

            offer = {
                "id": page.get("id", ""),
                "entreprise": _get_text(props.get("Entreprise", {}), "title"),
                "poste": _get_text(props.get("Poste", {}), "rich_text"),
                "ville": _get_text(props.get("Ville", {}), "rich_text"),
                "statut": _get_text(props.get("Statut", {}), "status"),
                "type_contrat": _get_text(props.get("Type de contrat", {}), "select"),
                "link": _get_text(props.get("Link", {}), "url"),
                "notes": _get_text(props.get("Notes", {}), "rich_text"),
                "contact": _get_text(props.get("Contact", {}), "rich_text"),
                "created_time": created,
            }

            # Try to extract score from notes
            notes = offer["notes"]
            score = None
            if "Score final:" in notes:
                try:
                    part = notes.split("Score final:")[1].split("/")[0].strip()
                    score = int(part)
                except (ValueError, IndexError):
                    pass
            elif "Score:" in notes:
                try:
                    part = notes.split("Score:")[1].split("/")[0].strip()
                    score = int(part)
                except (ValueError, IndexError):
                    pass
            offer["score"] = score

            offers.append(offer)

        has_more = data.get("has_more", False)
        start_cursor = data.get("next_cursor")

    print(f"Fetched {len(offers)} offers from Notion")
    return offers


def load_geo_cache():
    if os.path.exists(GEO_CACHE_FILE):
        with open(GEO_CACHE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_geo_cache(cache):
    with open(GEO_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def geocode_city(city, cache):
    """Geocode a city name using Nominatim. Returns (lat, lon) or None."""
    if not city:
        return None

    # Normalize city name for cache key
    key = city.strip().lower()
    if key in cache:
        return cache[key]

    # Clean city name: remove department numbers, postal codes, parentheticals
    # Handles formats like "69 - Lyon", "Montaigu-Vendée - 85", "Mougins (Cannes)"
    clean = city.strip()
    # Remove parenthetical content: "Mougins (Cannes)" → "Mougins"
    clean = re.sub(r"\s*\(.*?\)", "", clean)
    # Remove leading department number: "69 - Lyon" or "69- Lyon" → "Lyon"
    clean = re.sub(r"^\d{2,3}\s*-\s*", "", clean)
    # Remove trailing department number: "Montaigu-Vendée - 85" → "Montaigu-Vendée"
    clean = re.sub(r"\s+-\s+\d{2,3}$", "", clean)
    clean = clean.strip()
    if not clean:
        clean = city.strip()

    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": f"{clean}, France",
                "format": "json",
                "limit": 1,
                "countrycodes": "fr",
            },
            headers={"User-Agent": "JobDashboard/1.0"},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json()
        if results:
            lat = float(results[0]["lat"])
            lon = float(results[0]["lon"])
            cache[key] = [lat, lon]
            return [lat, lon]
        else:
            cache[key] = None
            return None
    except Exception as e:
        print(f"  Geocoding error for '{city}': {e}")
        cache[key] = None
        return None
    finally:
        time.sleep(1.1)  # Nominatim rate limit: 1 req/s


def main():
    offers = fetch_all_offers()

    # Geocode unique cities
    unique_cities = set(o["ville"] for o in offers if o["ville"])
    print(f"Geocoding {len(unique_cities)} unique cities...")

    cache = load_geo_cache()
    cities_to_geocode = [c for c in unique_cities if c.strip().lower() not in cache]
    print(f"  {len(cities_to_geocode)} new cities to geocode ({len(unique_cities) - len(cities_to_geocode)} cached)")

    for i, city in enumerate(cities_to_geocode):
        print(f"  [{i+1}/{len(cities_to_geocode)}] {city}...", end=" ")
        result = geocode_city(city, cache)
        print("OK" if result else "NOT FOUND")

    save_geo_cache(cache)

    # Attach coordinates to offers
    for offer in offers:
        coords = cache.get(offer["ville"].strip().lower()) if offer["ville"] else None
        offer["lat"] = coords[0] if coords else None
        offer["lon"] = coords[1] if coords else None

    # Write output
    output_path = os.path.join(os.path.dirname(__file__), "dashboard_data.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(offers, f, ensure_ascii=False, indent=2)

    # Stats
    statuses = {}
    geocoded = sum(1 for o in offers if o["lat"] is not None)
    for o in offers:
        s = o["statut"] or "Sans statut"
        statuses[s] = statuses.get(s, 0) + 1

    print(f"\nExported {len(offers)} offers to dashboard_data.json")
    print(f"Geocoded: {geocoded}/{len(offers)}")
    print("Statuts:", statuses)


if __name__ == "__main__":
    main()
