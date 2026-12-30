"""OLX scraper: search pages only -> data/raw/raw_olx.jsonl (ads NOT copied from Storia).

Run: python -u scripts/scrape_olx.py

Each search (city x rooms subcategory) shows at most 1000 ads (25 pages). If a search has more, it is
split recursively on price (search[filter_float_price:from/to]) until every interval has <= 1000.
Ads with partner.code == "storia" are copies of Storia ads and are skipped. Contact/user data and
photos are not saved. Resumes: finished searches are listed in data/raw/olx_done.txt.
"""
import json
import os
import re
import sys
import time
from datetime import date

import requests

UA = {"User-Agent": "Mozilla/5.0 (proiect universitar EDA)"}
PAUSE = 2.5
BASE = "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare"
CITIES = {"bucuresti": "bucuresti", "craiova": "craiova", "galati": "galati_76959", "iasi": "iasi_39939"}
ROOMS = {"1-camera": 1, "2-camere": 2, "3-camere": 3, "4-camere": 4}  # 4-camere = 4 or more
CAP = 1000
MAX_PRICE = 5_000_000
RAW = "data/raw"
OUT = f"{RAW}/raw_olx.jsonl"
DONE = f"{RAW}/olx_done.txt"
DROP = {"user", "contact", "photos", "photosSet", "safedeal", "delivery", "shop", "payAndShip", "promotion"}

session = requests.Session()
session.headers.update(UA)


def get_state(url, tries=4):
    for i in range(tries):
        try:
            r = session.get(url, timeout=30)
            time.sleep(PAUSE)
            if r.status_code in (429, 503):
                print(f"  {r.status_code}, waiting {60 * (i + 1)}s", flush=True)
                time.sleep(60 * (i + 1))
                continue
            m = re.search(r'window.__PRERENDERED_STATE__\s*=\s*(".*?");\s*\n', r.text, re.S)
            if r.ok and m:
                L = (json.loads(json.loads(m.group(1))).get("listing") or {}).get("listing")
                if L is None:
                    print(f"  no listing in state: {url}", flush=True)
                return L
            print(f"  {r.status_code} no state: {url}", flush=True)
            return None
        except requests.RequestException as e:
            print("  net error", type(e).__name__, flush=True)
            time.sleep(10 * (i + 1))
    return None


def url_for(city, sub, lo, hi, page):
    u = f"{BASE}/{sub}/{CITIES[city]}/"
    q = []
    if lo is not None:
        q.append(f"search%5Bfilter_float_price%3Afrom%5D={lo}")
    if hi is not None:
        q.append(f"search%5Bfilter_float_price%3Ato%5D={hi}")
    if page > 1:
        q.append(f"page={page}")
    return u + ("?" + "&".join(q) if q else "")


class Writer:
    def __init__(self):
        self.seen = set()
        if os.path.exists(OUT):
            with open(OUT, encoding="utf-8") as f:
                self.seen = {json.loads(l)["id"] for l in f if l.strip()}
        self.f = open(OUT, "a", encoding="utf-8")
        self.storia = self.kept = 0

    def add(self, ads, city, rooms):
        for a in ads:
            if (a.get("partner") or {}).get("code") == "storia":
                self.storia += 1
                continue
            if a["id"] in self.seen:
                continue
            self.seen.add(a["id"])
            rec = {k: v for k, v in a.items() if k not in DROP}
            rec.update(_city=city, _rooms=rooms, _scrape_date=date.today().isoformat())
            self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.kept += 1
        self.f.flush()


def crawl(w, done, city, sub, lo=None, hi=None):
    key = f"{city}|{sub}|{lo}|{hi}"
    if key in done:
        return
    first = get_state(url_for(city, sub, lo, hi, 1))
    if first is None:
        return
    total = max(first["totalElements"], first.get("visibleElements") or 0)
    if total > CAP:
        a, b = lo or 0, hi or MAX_PRICE
        if b - a <= 1000:  # cannot split further; take the visible 1000
            print(f"  cannot split {key} ({total})", flush=True)
        else:
            mid = (a + b) // 2 if hi else min(300_000, (a + b) // 2)
            crawl(w, done, city, sub, a, mid)
            crawl(w, done, city, sub, mid + 1, b)
            with open(DONE, "a") as f:
                f.write(key + "\n")
            return
    w.add(first["ads"], city, ROOMS[sub])
    for p in range(2, min(first["totalPages"], 25) + 1):
        L = get_state(url_for(city, sub, lo, hi, p))
        if L:
            w.add(L["ads"], city, ROOMS[sub])
    with open(DONE, "a") as f:
        f.write(key + "\n")
    print(f"{key}: {total} ads, kept so far {w.kept}, storia copies skipped {w.storia}", flush=True)


def main():
    os.makedirs(RAW, exist_ok=True)
    done = set()
    if os.path.exists(DONE):
        with open(DONE) as f:
            done = {l.strip() for l in f}
    w = Writer()
    for city in ["craiova", "galati", "iasi", "bucuresti"]:
        for sub in ROOMS:
            crawl(w, done, city, sub)
    print(f"done: {len(w.seen)} OLX-only ads in {OUT}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
