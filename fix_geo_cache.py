"""
Purge corrupted geo_cache entries that were geocoded with the broken city name cleaner.
The old code split on "-" which caused department-prefixed cities (e.g. "69 - Lyon")
to be geocoded as department numbers, and compound names (e.g. "Montaigu-Vendée")
to be truncated.

This script identifies likely bad entries and removes them so they can be re-geocoded.
"""

import json
import re
import os

GEO_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "geo_cache.json")

with open(GEO_CACHE_FILE, "r", encoding="utf-8") as f:
    cache = json.load(f)

print(f"Total cache entries: {len(cache)}")

# Patterns that indicate the old code would have produced wrong results:
# 1. Keys with "XX - city" format (department prefix) where the old code took just "XX"
# 2. Keys with "city - XX" format (department suffix) where city contains hyphens
#    e.g. "montaigu-vendée - 85" → old code took "montaigu"
# 3. General: any key where the old split("-")[0] would give a different geocoding input

bad_keys = []
for key, coords in cache.items():
    if coords is None:
        continue  # Skip known-unfound entries
    
    # Simulate the OLD broken cleaning
    old_clean = key.split("(")[0].split("-")[0].strip()
    
    # Simulate the NEW correct cleaning
    new_clean = key.strip()
    new_clean = re.sub(r"\s*\(.*?\)", "", new_clean)
    new_clean = re.sub(r"^\d{2,3}\s*-\s*", "", new_clean)
    new_clean = re.sub(r"\s+-\s+\d{2,3}$", "", new_clean)
    new_clean = new_clean.strip()
    
    if old_clean.lower() != new_clean.lower():
        bad_keys.append(key)
        print(f"  BAD: '{key}' -> old='{old_clean}' vs new='{new_clean}' -> coords={coords}")

print(f"\nFound {len(bad_keys)} corrupted entries to purge")

for key in bad_keys:
    del cache[key]

with open(GEO_CACHE_FILE, "w", encoding="utf-8") as f:
    json.dump(cache, f, ensure_ascii=False, indent=2)

print(f"Purged cache saved. Remaining entries: {len(cache)}")
print("\nNow run: python dashboard_data.py  to re-geocode the purged cities")
