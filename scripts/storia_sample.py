"""Prototype: fetch N Storia ad pages per city and measure which plan fields are filled.

Run: python scripts/storia_sample.py [N]   (default N=10, ~2.5 s per request)
Writes data/sample_storia_test.csv with structured fields only (no description, no contact data)
and prints the fill rate of each column.
"""
import csv
import json
import os
import re
import sys
import time
from datetime import date

import requests

UA = {"User-Agent": "Mozilla/5.0 (proiect universitar EDA)"}
PAUSE = 2.5
SEARCH = {
    "bucuresti": "https://www.storia.ro/ro/rezultate/vanzare/apartament/bucuresti",
    "craiova": "https://www.storia.ro/ro/rezultate/vanzare/apartament/dolj/craiova",
    "galati": "https://www.storia.ro/ro/rezultate/vanzare/apartament/galati/galati",
    "iasi": "https://www.storia.ro/ro/rezultate/vanzare/apartament/iasi/iasi",
}
# Seen on 28 dec. 2026: floor_1 ... floor_N, ground_floor. Other values map to None.
FLOOR = {"ground_floor": 0}
ROOMS = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5, "SIX": 6, "SEVEN": 7, "EIGHT": 8, "NINE": 9, "TEN": 10, "MORE": 10}


def next_data(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1))["props"]["pageProps"]


def get(url):
    r = requests.get(url, headers=UA, timeout=30)
    time.sleep(PAUSE)
    r.raise_for_status()
    return r.text


def parse_floor(v):
    if not v:
        return None
    m = re.search(r"floor_(\d+)", v)
    if m:
        return int(m.group(1))
    return FLOOR.get(v)


def parse_ad(ad, city):
    ch = {c["key"]: c["value"] for c in ad.get("characteristics", [])}
    tgt = ad.get("target", {})
    loc = ad.get("location", {})
    coords = loc.get("coordinates") or {}
    radius = (loc.get("mapDetails") or {}).get("radius")
    districts = [l["name"] for l in (loc.get("reverseGeocoding") or {}).get("locations", []) if l["locationLevel"] in ("district", "residential")]
    extras = tgt.get("Extras_types") or []
    price = float(ch["price"]) if ch.get("price") else None
    area = float(ch["m"]) if ch.get("m") else None
    yb = int(ch["build_year"]) if ch.get("build_year", "").isdigit() else None
    return {
        "listing_id": ad["id"],
        "source_site": "storia",
        "url": ad["url"],
        "scrape_date": date.today().isoformat(),
        "city": city,
        "neighborhood": districts[-1] if districts else None,
        "lat": coords.get("latitude"),
        "lon": coords.get("longitude"),
        "geo_radius_m": radius,
        "price": price,
        "surface_util": area,
        "price_per_m2": round(price / area, 2) if price and area else None,
        "rooms": int(ch["rooms_num"]) if ch.get("rooms_num", "").isdigit() else None,
        "floor": parse_floor(ch.get("floor_no")),
        "total_floors": int(ch["building_floors_num"]) if ch.get("building_floors_num", "").isdigit() else None,
        "year_built": yb,
        "building_type": ch.get("building_type"),
        "building_material": ch.get("building_material"),
        "heating": ch.get("heating"),
        "has_balcony": int("balcony" in extras) if extras else None,
        "has_parking": int(any(e in extras for e in ("garage", "parking"))) if extras else None,
        "compartimentare": (tgt.get("Divisioning_type") or [None])[0],
        "market": ch.get("market"),
        "advertiser": tgt.get("user_type"),
        "posted_via_olx": int((ad.get("agency") or {}).get("name") == "Anunt adaugat de pe OLX.ro"),
    }


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    rows = []
    for city, url in SEARCH.items():
        items = next_data(get(url))["data"]["searchAds"]["items"]
        for it in [i for i in items if not i.get("isPromoted")][:n]:
            try:
                ad = next_data(get("https://www.storia.ro/ro/oferta/" + it["slug"]))["ad"]
                rows.append(parse_ad(ad, city))
            except Exception as e:  # noqa: BLE001
                print("skip", it["slug"], type(e).__name__, e)
        print(city, "done", len(rows))
    os.makedirs("data", exist_ok=True)
    with open("data/sample_storia_test.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"\n{len(rows)} rows -> data/sample_storia_test.csv\nfill rate:")
    for k in rows[0]:
        filled = sum(r[k] not in (None, "") for r in rows)
        print(f"  {k:18s} {filled:3d}/{len(rows)}")
    radii = {}
    for r in rows:
        radii[r["geo_radius_m"]] = radii.get(r["geo_radius_m"], 0) + 1
    print("geo radius (m) distribution:", radii)


if __name__ == "__main__":
    main()
