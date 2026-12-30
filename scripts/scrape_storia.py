"""Storia scraper: search pages -> index, then ad pages -> data/raw/raw_storia.jsonl.

Run:
  python -u scripts/scrape_storia.py index            # all search pages of the 4 cities
  python -u scripts/scrape_storia.py ads [--buc N]    # ad pages: all of Craiova/Galati/Iasi + N random Bucharest (default 4000)

Both phases resume where they stopped (already saved pages/ids are skipped).
One request every PAUSE seconds, one thread. Only pages allowed by robots.txt (/ro/rezultate, /ro/oferta).
Saved: the ad JSON without contact data (owner, agency, contactDetails), images and the advertiser's other ads.
Order of ad fetching: first 200 Bucharest ads (for sample_200.csv), then the small cities, then the rest of Bucharest.
"""
import argparse
import json
import os
import random
import re
import sys
import time
from datetime import date

import requests

UA = {"User-Agent": "Mozilla/5.0 (proiect universitar EDA)"}
PAUSE = 2.5
BASE = "https://www.storia.ro"
SEARCH = {
    "bucuresti": "/ro/rezultate/vanzare/apartament/bucuresti",
    "craiova": "/ro/rezultate/vanzare/apartament/dolj/craiova",
    "galati": "/ro/rezultate/vanzare/apartament/galati/galati",
    "iasi": "/ro/rezultate/vanzare/apartament/iasi/iasi",
}
RAW = "data/raw"
INDEX = f"{RAW}/storia_index.jsonl"
PAGES_DONE = f"{RAW}/storia_index_pages.txt"
ADS = f"{RAW}/raw_storia.jsonl"
ERRORS = f"{RAW}/storia_errors.txt"
DROP = {"owner", "agency", "contactDetails", "userAdverts", "images", "seo", "paginatedUnits", "unitGroups", "links", "videos"}
OLX_AGENCY = "Anunt adaugat de pe OLX.ro"

session = requests.Session()
session.headers.update(UA)


def get(url, tries=4):
    for i in range(tries):
        try:
            r = session.get(url, timeout=30)
            time.sleep(PAUSE)
            if r.status_code in (429, 503):
                wait = 60 * (i + 1)
                print(f"  {r.status_code}, waiting {wait}s", flush=True)
                time.sleep(wait)
                continue
            return r
        except requests.RequestException as e:
            print("  net error", type(e).__name__, flush=True)
            time.sleep(10 * (i + 1))
    return None


def next_data(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1))["props"]["pageProps"] if m else None


def read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [l.rstrip("\n") for l in f if l.strip()]


def index():
    done = set(read_lines(PAGES_DONE))
    seen = {json.loads(l)["id"] for l in read_lines(INDEX)}
    with open(INDEX, "a", encoding="utf-8") as out, open(PAGES_DONE, "a", encoding="utf-8") as pd:
        for city, path in SEARCH.items():
            page, total = 1, None
            while total is None or page <= total:
                key = f"{city}:{page}"
                if key in done and total is not None:
                    page += 1
                    continue
                r = get(f"{BASE}{path}?page={page}")
                data = next_data(r.text) if r is not None and r.ok else None
                if not data:
                    print(f"{key} failed ({r.status_code if r is not None else 'no response'})", flush=True)
                    if total is None:
                        break
                    page += 1
                    continue
                sa = data["data"]["searchAds"]
                total = sa["pagination"]["totalPages"]
                if key not in done:
                    new = 0
                    for it in sa["items"]:
                        if it["id"] in seen:
                            continue
                        seen.add(it["id"])
                        new += 1
                        out.write(json.dumps({"id": it["id"], "slug": it["slug"], "city": city, "page": page,
                                              "promoted": bool(it.get("isPromoted"))}, ensure_ascii=False) + "\n")
                    out.flush()
                    pd.write(key + "\n")
                    pd.flush()
                    done.add(key)
                    if page % 25 == 0 or page == total:
                        print(f"{city} page {page}/{total}, +{new}, index {len(seen)}", flush=True)
                page += 1


def ads(n_buc):
    idx = [json.loads(l) for l in read_lines(INDEX)]
    have = {json.loads(l)["id"] for l in read_lines(ADS)}
    buc = [i for i in idx if i["city"] == "bucuresti"]
    random.Random(0).shuffle(buc)
    buc = buc[:n_buc]
    small = [i for i in idx if i["city"] != "bucuresti"]
    order = buc[:200] + small + buc[200:]
    todo = [i for i in order if i["id"] not in have]
    print(f"{len(order)} targets, {len(have)} already saved, {len(todo)} to fetch "
          f"(~{len(todo) * (PAUSE + 0.5) / 3600:.1f} h)", flush=True)
    with open(ADS, "a", encoding="utf-8") as out, open(ERRORS, "a", encoding="utf-8") as err:
        for k, it in enumerate(todo, 1):
            r = get(f"{BASE}/ro/oferta/{it['slug']}")
            data = next_data(r.text) if r is not None and r.ok else None
            ad = (data or {}).get("ad")
            if not ad:
                err.write(f"{it['id']}\t{it['slug']}\t{r.status_code if r is not None else 'none'}\n")
                err.flush()
                continue
            rec = {k: v for k, v in ad.items() if k not in DROP}
            rec["posted_via_olx"] = int((ad.get("agency") or {}).get("name") == OLX_AGENCY)
            rec["_city"] = it["city"]
            rec["_scrape_date"] = date.today().isoformat()
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if k % 100 == 0:
                print(f"{k}/{len(todo)} ads ({it['city']})", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["index", "ads"])
    ap.add_argument("--buc", type=int, default=4000)
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    index() if a.phase == "index" else ads(a.buc)


if __name__ == "__main__":
    sys.exit(main())
