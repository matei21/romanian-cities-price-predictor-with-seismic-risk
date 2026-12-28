"""Access test from the project plan: can each listing site be fetched with plain requests?

Run: python scripts/access_test.py
Writes results to stdout; no data is saved.
"""
import re
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (proiect universitar EDA)"}

URLS = {
    # storia.ro: search results, apartments for sale
    "storia_bucuresti": "https://www.storia.ro/ro/rezultate/vanzare/apartament/bucuresti",
    "storia_craiova": "https://www.storia.ro/ro/rezultate/vanzare/apartament/dolj/craiova",
    "storia_galati": "https://www.storia.ro/ro/rezultate/vanzare/apartament/galati/galati",
    "storia_iasi": "https://www.storia.ro/ro/rezultate/vanzare/apartament/iasi/iasi",
    # olx.ro: real-estate category, apartments for sale
    "olx_bucuresti": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/bucuresti/",
    "olx_craiova": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/craiova/",
    "olx_galati": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/galati_76959/",
    "olx_iasi": "https://www.olx.ro/imobiliare/apartamente-garsoniere-de-vanzare/iasi_39939/",
    # imobiliare.ro: optional source
    "imobiliare_bucuresti": "https://www.imobiliare.ro/vanzare-apartamente/bucuresti",
    "imobiliare_iasi": "https://www.imobiliare.ro/vanzare-apartamente/iasi",
}


def main():
    for name, url in URLS.items():
        try:
            r = requests.get(url, headers=UA, timeout=20)
            text = r.text
            print(
                f"{name:22s} {r.status_code} len={len(text):>8d} "
                f"next_data={'__NEXT_DATA__' in text} "
                f"captcha={bool(re.search(r'captcha|cf-chl|challenge-platform', text, re.I))} "
                f"final={r.url}"
            )
        except Exception as e:  # noqa: BLE001
            print(f"{name:22s} ERROR {type(e).__name__}: {e}")
        time.sleep(2.5)


if __name__ == "__main__":
    main()
