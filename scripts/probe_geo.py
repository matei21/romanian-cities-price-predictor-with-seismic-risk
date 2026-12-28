"""Probe the geo part of the plan: OSM points per city (osmnx) and Nominatim geocoding.

Run: python -u scripts/probe_geo.py [city ...]
One combined Overpass query per city (all tags at once), then counts per feature group.
Caches osmnx responses in ./cache (git-ignored).
"""
import os
import sys
import time

import osmnx as ox
from geopy.extra.rate_limiter import RateLimiter
from geopy.geocoders import Nominatim

ox.settings.use_cache = True
ox.settings.cache_folder = "cache/osmnx"
ox.settings.requests_timeout = 600
ox.settings.overpass_settings = "[out:json][timeout:{timeout}]{maxsize}"
ox.settings.http_user_agent = "proiect-universitar-eda (osmnx)"
ox.settings.log_console = True
# overpass-api.de has two backends; on 28 dec. 2026 lz4 (65.109.112.52) timed out from our network,
# z (162.55.144.139) worked. Override with OVERPASS_URL if needed.
ox.settings.overpass_url = os.environ.get("OVERPASS_URL", "https://z.overpass-api.de/api")

CITIES = {
    "bucuresti": "Municipiul București, România",
    "craiova": "Craiova, Dolj, România",
    "galati": "Galați, România",
    "iasi": "Iași, România",
}

TAGS = {
    "station": "subway",
    "railway": ["subway_entrance", "tram_stop"],
    "highway": "bus_stop",
    "shop": True,
    "amenity": ["school", "kindergarten", "pharmacy"],
    "leisure": "park",
    "place": ["suburb", "neighbourhood", "quarter"],
}


def has(f, col, vals):
    if col not in f.columns:
        return 0
    s = f[col]
    return int(s.notna().sum()) if vals is True else int(s.isin(vals).sum())


def main():
    cities = sys.argv[1:] or list(CITIES)
    for city in cities:
        place = CITIES[city]
        t0 = time.time()
        f = ox.features_from_place(place, TAGS)
        groups = {
            "metro": has(f, "station", ["subway"]) + has(f, "railway", ["subway_entrance"]),
            "transit": has(f, "highway", ["bus_stop"]) + has(f, "railway", ["tram_stop"]),
            "supermarket": has(f, "shop", ["supermarket"]),
            "shops": has(f, "shop", True),
            "schools": has(f, "amenity", ["school", "kindergarten"]),
            "pharmacies": has(f, "amenity", ["pharmacy"]),
            "parks": has(f, "leisure", ["park"]),
            "suburbs": has(f, "place", ["suburb", "neighbourhood", "quarter"]),
        }
        print(f"== {city}: {len(f)} features in {time.time() - t0:.0f}s -> {groups}", flush=True)

    geolocator = Nominatim(user_agent="proiect-universitar-eda", timeout=20)
    geocode = RateLimiter(geolocator.geocode, min_delay_seconds=1.1)
    for q in [
        "Strada Academiei 15, București, România",
        "Bulevardul Carol I 10, Iași, România",
        "Calea București 126, Craiova, România",
        "Strada Domnească 25, Galați, România",
        "Bloc C32, Tiglina I, Galați, România",
    ]:
        loc = geocode(q)
        res = None if loc is None else (round(loc.latitude, 5), round(loc.longitude, 5), loc.raw.get("addresstype"))
        print(f"nominatim {q!r}: {res}", flush=True)


if __name__ == "__main__":
    main()
