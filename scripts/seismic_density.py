"""How many seismic-list buildings fall within r metres of a listing? Tests whether a radius match
(e.g. 1 km) can stand in for an exact building match for `in_seismic_list`.

Run: python -u scripts/seismic_density.py AMCCRS_JSON [N]
AMCCRS_JSON = the Ninja Tables JSON of https://amccrs-pmb.ro/lista-imobile-2/ (see the plan PDF).
Geocodes a random sample of N list addresses with Nominatim (1 req/s, cached in cache/geocode.json),
then, for the Storia sample listings in Bucharest (data/sample_storia_test.csv), counts sample list
buildings within 100/250/500/1000 m and scales to the full list.
"""
import json
import math
import os
import random
import re
import sys

import pandas as pd
from geopy.extra.rate_limiter import RateLimiter
from geopy.geocoders import Nominatim

CACHE = "cache/geocode.json"


def hav(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    d = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(d))


def main():
    rows = [r["value"] for r in json.load(open(sys.argv[1], encoding="utf-8"))]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    random.seed(0)
    sample = random.sample(rows, n)
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    geocode = RateLimiter(Nominatim(user_agent="proiect-universitar-eda", timeout=20).geocode, min_delay_seconds=1.1)
    pts = []
    for r in sample:
        street = re.sub(r"\(.*?\)", "", r["adresa"]).strip()
        nr = re.split(r"[^\w]", r["nr"].strip())[0] if r["nr"].strip() else ""
        q = f"{street} {nr}, București, România"
        if q not in cache:
            loc = geocode(q)
            cache[q] = None if loc is None else [loc.latitude, loc.longitude, loc.raw.get("addresstype")]
        if cache[q] and cache[q][2] in ("building", "house", "amenity", "place"):
            pts.append(cache[q][:2])
    os.makedirs("cache", exist_ok=True)
    json.dump(cache, open(CACHE, "w", encoding="utf-8"))
    scale = len(rows) / n
    print(f"geocoded to building level: {len(pts)}/{n}; scale to full list x{scale:.1f}")

    listings = pd.read_csv("data/sample_storia_test.csv").query("city == 'bucuresti'")
    for _, l in listings.iterrows():
        d = [hav((l.lat, l.lon), p) for p in pts]
        counts = {r: round(sum(x <= r for x in d) * scale) for r in (100, 250, 500, 1000)}
        print(f"listing {l.listing_id} ({l.neighborhood}, radius {l.geo_radius_m} m): est. list buildings within {counts}")


if __name__ == "__main__":
    main()
