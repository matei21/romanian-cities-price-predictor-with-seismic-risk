"""Probe Storia and OLX search pages in the 4 cities: totals, pagination, field coverage, overlap.

Run: python scripts/probe_sites.py
Fetches page 1 (and page 2 for OLX) per city, with 2.5 s between requests. Prints a summary;
writes nothing to disk.
"""
import collections
import json
import re
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (proiect universitar EDA)"}
PAUSE = 2.5

STORIA = {
    "bucuresti": "https://www.storia.ro/ro/rezultate/vanzare/apartament/bucuresti",
    "craiova": "https://www.storia.ro/ro/rezultate/vanzare/apartament/dolj/craiova",
    "galati": "https://www.storia.ro/ro/rezultate/vanzare/apartament/galati/galati",
    "iasi": "https://www.storia.ro/ro/rezultate/vanzare/apartament/iasi/iasi",
}
OLX = {
    "bucuresti": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/bucuresti/",
    "craiova": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/craiova/",
    "galati": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/galati_76959/",
    "iasi": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/iasi_39939/",
}


def get(url):
    r = requests.get(url, headers=UA, timeout=30)
    time.sleep(PAUSE)
    r.raise_for_status()
    return r.text


def storia_search(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1))["props"]["pageProps"]["data"]["searchAds"]


def olx_state(html):
    m = re.search(r"window\.__PRERENDERED_STATE__\s*=\s*(\".*?\");\s*\n", html, re.S)
    return json.loads(json.loads(m.group(1)))["listing"]["listing"]


def main():
    print("== storia.ro")
    for city, url in STORIA.items():
        s = storia_search(get(url))
        items = s["items"]
        from_olx = sum((i.get("agency") or {}).get("name") == "Anunt adaugat de pe OLX.ro" for i in items)
        print(f"{city:10s} total={s['pagination']['totalItems']:>6} pages={s['pagination']['totalPages']:>4} "
              f"items_p1={len(items)} posted_via_olx={from_olx}")

    print("== olx.ro")
    for city, url in OLX.items():
        L = olx_state(get(url))
        ads = L["ads"]
        partner = collections.Counter((a.get("partner") or {}).get("code") or "olx" for a in ads)
        keys = collections.Counter(p["key"] for a in ads for p in a["params"])
        exact = sum(bool(a["map"].get("show_detailed")) for a in ads)
        p2 = olx_state(get(url + "?page=2"))
        print(f"{city:10s} total={L['totalElements']:>6} visible={L['visibleElements']:>6} pages={L['totalPages']:>3} "
              f"ads_p1={len(ads)} partner={dict(partner)} exact_coords={exact}/{len(ads)} "
              f"p2_page={p2['pageNumber']} p2_ads={len(p2['ads'])}")
        print(f"           params: {dict(keys)}")


if __name__ == "__main__":
    main()
