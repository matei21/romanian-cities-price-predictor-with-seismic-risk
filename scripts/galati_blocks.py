"""Geocode the Galați "Blocuri expertizate" list (Primăria Galați) to building-level coordinates.

Run: python scripts/galati_blocks.py [RAW_DIR] [OUT_CSV]
  RAW_DIR (default data/raw/galati) must contain:
    galati.html        - https://www.primariagalati.ro/portal/galati/portal.nsf/AllByUNID/blocuri-expertizate-0001ba4a
    imo360.html        - https://www.imo360.ro/harta-risc-seismic/galati (embedded per-building lat/lng)
    galati_bld.json    - Overpass: Galați buildings with name / addr:housename (out center tags)
    osm_places.json    - Overpass: nwr[place~suburb|neighbourhood|quarter|city_block](45.38,27.93,45.50,28.12)
    osm_addr.json      - Overpass: nwr[addr:street~Domneasc|Cezar|Milcov|1 Decembrie|Fraternit|Portului|
                         Siderurgi|neanu|Regiment 11|Furnali|Navelor][addr:housenumber] + nwr[name~oim|Mure|min|Cezar,i]
                         in the same bbox (out center tags)
    osm_cantemir.json  - Overpass: nwr[name~Cantemir] + buildings named "S13" in (45.30,27.80,45.55,28.20)
  Missing osm_*.json files are fetched from https://z.overpass-api.de (a few seconds apart).
  OUT_CSV default data/galati_blocks_geocoded.csv

Method, per list row (row 44 holds two blocks and is split):
  1. OSM block code + street: building whose name/addr:housename == block code and whose addr:street matches
     the row's street; housenumber equal -> high, otherwise the nearest housenumber -> medium.
  2. OSM block code + district (rows with no street, e.g. "Bl. C32-Tiglina I"): codes repeat across
     districts, so a candidate is kept only if its nearest OSM place node is the row's district.
  3. OSM address (street + housenumber) when the code is not in OSM -> medium.
  4. MANUAL dict (web-checked, URLs in notes).
  5. imo360 point (building placement -> medium, street placement -> street level, low).
  imo360 and OSM points are compared; > 150 m apart is flagged in notes.
"""
import difflib
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

import pandas as pd

OVERPASS = "https://z.overpass-api.de/api/interpreter"
BBOX = "45.38,27.93,45.50,28.12"
QUERIES = {
    "osm_places.json": f'[out:json][timeout:90];(nwr["place"~"suburb|neighbourhood|quarter|city_block"]({BBOX}););out center tags;',
    "osm_addr.json": (
        '[out:json][timeout:120];(nwr["addr:street"~"Domneasc|Cezar|Milcov|1 Decembrie|Fraternit|Portului|Siderurgi|neanu|'
        f'Regiment 11|Furnali|Navelor"]["addr:housenumber"]({BBOX});nwr["name"~"oim|Mure|min|Cezar",i]({BBOX}););out center tags;'
    ),
    "osm_cantemir.json": (
        '[out:json][timeout:120];(nwr["name"~"Cantemir"](45.30,27.80,45.55,28.20);'
        'nwr["building"]["name"~"S ?13$"](45.30,27.80,45.55,28.20);'
        'nwr["addr:housename"~"S ?13$"](45.30,27.80,45.55,28.20););out center tags;'
    ),
}

# list district label -> OSM place name (nearest-place-node test)
DISTRICTS = {
    "tiglina i": "Țiglina 1",
    "micro 17": "Micro 17",
    "mico 17": "Micro 17",
    "micro 19": "Micro 19",
    "mazepa": "Mazepa 1",
    "cantemir": "Dimitrie Cantemir",
    "centru": None,
    "gara cfr": None,
}
STREET_ALIASES = {"vilcovici": "valcovici"}

# Web-checked / manual placements: source_row -> list of block entries.
CAMPUS = "https://www.economica.net/primaria-galati-a-atribuit-contractul-de-construire-a-unui-compus-modern-pentru-invatamant-dual-care-sa-curpinda-patru-camine-pentru-300-de-elevi_844574.html/amp"
MANUAL = {
    25: dict(lat=45.44954, lon=28.022954, geo_level="building", conf="low",
             src="manual",
             notes="no 'Bloc C' with addr Bd. Milcov 25 in OSM; nearest unaddressed OSM 'Bloc C' (way 45036548) "
                   "~80 m from Bd. Milcov 25A, on the back of the Aurel Vlaicu school campus"),
    57: dict(lat=45.448428, lon=28.02566, geo_level="building", conf="medium",
             src=f"web:{CAMPUS}",
             notes="1 Decembrie 1918 nr. 25 = Liceul Tehnologic 'Aurel Vlaicu' campus (web); "
                   "OSM unaddressed 'Bloc F' (way 327148209) on that campus"),
    59: dict(lat=45.449372, lon=28.024105, geo_level="building", conf="medium",
             src=f"web:{CAMPUS}",
             notes="campus of Liceul Tehnologic 'Aurel Vlaicu' (1 Dec 1918 nr. 25); OSM way 242519217 'A, sc.1'"),
    60: dict(lat=45.448142, lon=28.023902, geo_level="street", conf="low",
             src=f"web:{CAMPUS}",
             notes="Camin C not separately mapped in OSM (A, B, D are); placed at the school building "
                   "(OSM way 47249663, Grup scolar Industrial Metalurgic), same campus, <150 m error"),
    61: dict(lat=45.449451, lon=28.023519, geo_level="building", conf="medium",
             src=f"web:{CAMPUS}",
             notes="campus of Liceul Tehnologic 'Aurel Vlaicu' (1 Dec 1918 nr. 25); OSM way 242519218 'B, sc.1'"),
    62: dict(lat=(45.442851 + 45.443165) / 2, lon=(28.013447 + 28.013468) / 2, geo_level="building", conf="high",
             src="osm_name",
             notes="two buildings: OSM 'Bloc A' (way 45330715) and 'Bloc B' (way 45330720), both Bd. Siderurgistilor 50 "
                   "('Caminele combinatului'); midpoint, ~35 m apart"),
}
# rows whose block code is given but the text is too irregular for the regex parser
PARSE_OVERRIDES = {
    3: dict(code="R", district="micro 17", street="barbosi", num=None),
    6: dict(code="I", district="micro 17", street=None, num=None),
    7: dict(code="M19", district="micro 19", street=None, num=None),
    8: dict(code="C", district="centru", street="domneasca", num="19"),
    9: dict(code="D2", district="tiglina i", street=None, num=None),
    20: dict(code="C", district=None, street="cezar", num=None),
    29: dict(code="CF3", district=None, street="maramures", num=None),
    30: dict(code="S13", district="cantemir", street=None, num=None),
    31: dict(code="CF3", district="gara cfr", street=None, num=None),
    45: dict(code="SOIM", district=None, street="fraternitatii", num="1"),
    54: dict(code="MURES", district=None, street="portului", num="45"),
    56: dict(code="PR3B", district=None, street="galati", num="7"),
    57: dict(code="F", district=None, street="1918", num="25"),
    58: dict(code="R3", district=None, street="navelor", num="6"),
    59: dict(code="CAMIN A", district=None, street="1918", num="25"),
    60: dict(code="CAMIN C", district=None, street="1918", num="25"),
    61: dict(code="CAMIN B", district=None, street="1918", num="25"),
    62: dict(code="CAMIN A+B", district=None, street="siderurgistilor", num="50"),
}


def ascii_(s):
    s = (s or "").replace("ş", "ș").replace("ţ", "ț").replace("Ş", "Ș").replace("Ţ", "Ț")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def hav(la1, lo1, la2, lo2):
    la1, lo1, la2, lo2 = map(math.radians, (la1, lo1, la2, lo2))
    d = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(d))


def norm_code(x):
    x = ascii_(x).split(",")[0].strip()
    x = re.sub(r"^(bloc|bl\.?)\s*", "", x)
    return x.replace(" ", "").upper()


def street_key(s):
    w = re.findall(r"[a-z0-9]+", ascii_(s))
    w = [t for t in w if t not in ("strada", "str", "bulevardul", "bd", "aleea", "calea", "nr")]
    k = w[-1] if w else ""
    return STREET_ALIASES.get(k, k)


def num_int(s):
    m = re.match(r"\d+", s or "")
    return int(m.group()) if m else None


def fetch_missing(raw):
    for fn, q in QUERIES.items():
        p = os.path.join(raw, fn)
        if os.path.exists(p):
            continue
        req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": q}).encode(),
                                     headers={"User-Agent": "research-geocoder/0.1"})
        with urllib.request.urlopen(req, timeout=180) as r, open(p, "wb") as f:
            f.write(r.read())
        time.sleep(5)


def load_osm(raw):
    pool = {}
    for fn in ("galati_bld.json", "osm_addr.json", "osm_cantemir.json"):
        for e in json.load(open(os.path.join(raw, fn), encoding="utf-8"))["elements"]:
            la = e.get("lat") or e.get("center", {}).get("lat")
            lo = e.get("lon") or e.get("center", {}).get("lon")
            if la is None or "highway" in e["tags"] or e["tags"].get("public_transport"):
                continue
            pool[(e["type"], e["id"])] = dict(id=f"{e['type']}/{e['id']}", lat=la, lon=lo, tags=e["tags"])
    places = []
    for fn in ("osm_places.json", "osm_cantemir.json"):
        for e in json.load(open(os.path.join(raw, fn), encoding="utf-8"))["elements"]:
            t = e["tags"]
            if "place" in t or (t.get("landuse") == "residential" and "Cantemir" in t.get("name", "")):
                la = e.get("lat") or e.get("center", {}).get("lat")
                lo = e.get("lon") or e.get("center", {}).get("lon")
                if t["name"] not in [p[0] for p in places]:
                    places.append((t["name"], la, lo))
    return list(pool.values()), places


def load_imo(path):
    s = open(path, encoding="utf-8").read().replace('\\"', '"')
    out = {}
    for m in re.finditer(r'\{"id":(\d+),"addressText":.*?"lng":(null|[0-9.]+)\}', s):
        o = json.loads(m.group(0))
        out[o["id"]] = o
    return list(out.values())


def parse_list(path):
    t = pd.read_html(path)[0].iloc[1:]
    rows = []
    for nr, txt, cls in t.itertuples(index=False):
        r = int(re.sub(r"\D", "", str(nr)))
        cls = None if pd.isna(cls) else str(cls).split()[0]
        if r == 44:  # two blocks in one cell
            rows.append(dict(source_row=r, raw="Str Furnalistilor nr. 4, bl. D1 (sc 1,4)", cls=cls))
            rows.append(dict(source_row=r, raw="Str Furnalistilor, nr. 4, bl. D11, sc 2,3)", cls=cls))
        elif r == 47:  # one block, four staircases
            rows.append(dict(source_row=r, raw=str(txt), cls=cls))
        else:
            rows.append(dict(source_row=r, raw=str(txt), cls=cls))
    for row in rows:
        a = ascii_(row["raw"])
        code = re.search(r"\bbl\.?\s*([a-z0-9]+)", a)
        st = re.search(r"(?:str\.?|bd)\s+([a-z0-9 .]+?)\s*,?\s*(?:nr\.|nr\b|,|$)", a)
        num = re.search(r"\bnr\.?\s*(\d+)", a)
        dist = next((k for k in DISTRICTS if k in a), None)
        row.update(code=code.group(1).upper() if code else None, street=street_key(st.group(1)) if st else None,
                   num=num.group(1) if num else None, district=dist)
        if row["source_row"] in PARSE_OVERRIDES:
            row.update(PARSE_OVERRIDES[row["source_row"]])
    return rows


def osm_match(row, osm, places):
    """-> (point dict, confidence, source, note) or None"""
    code, street, num = row["code"], row["street"], row["num"]
    cands = [o for o in osm if code and any(norm_code(o["tags"].get(k, "")) == code for k in ("name", "addr:housename"))]
    if street:
        on_st = [o for o in cands if street_key(o["tags"].get("addr:street", "")) == street]
        if on_st:
            # several OSM features for one building (node + way) -> prefer ways
            exact = [o for o in on_st if num and o["tags"].get("addr:housenumber", "").lower() == num.lower()]
            if exact:
                o = sorted(exact, key=lambda o: o["id"].startswith("node"))[0]
                return o, "high", "osm_name", f"OSM {o['id']} code+street+number"
            if not num and len({(round(o['lat'], 3), round(o['lon'], 3)) for o in on_st}) == 1:
                o = on_st[0]
                return o, "high", "osm_name", f"OSM {o['id']} code+street (list has no number)"
            n = num_int(num)
            o = min(on_st, key=lambda o: abs((num_int(o["tags"].get("addr:housenumber")) or 999) - (n or 0)))
            return o, "medium", "osm_name", (f"OSM {o['id']} code+street; OSM housenumber "
                                             f"{o['tags'].get('addr:housenumber')} != list nr {num}")
        if num:  # code not on that street -> plain address match
            ad = [o for o in osm if street_key(o["tags"].get("addr:street", "")) == street
                  and o["tags"].get("addr:housenumber", "").lower() == num.lower()]
            ad.sort(key=lambda o: ("building" not in o["tags"], o["id"].startswith("node")))
            if ad:
                o = ad[0]
                nm = o["tags"].get("name", "")
                return o, "medium", "osm_addr", (f"code {code} not in OSM on this street; address match OSM {o['id']}"
                                                 + (f" (named '{nm}')" if nm else ""))
        return None
    want = DISTRICTS.get(row["district"])
    if want is None:
        if len(cands) == 1:
            o = cands[0]
            return o, "medium", "osm_name", f"OSM {o['id']} unique code in city (no district polygon)"
        return None
    ok = []
    for o in cands:
        ds = sorted((hav(o["lat"], o["lon"], p[1], p[2]), p[0]) for p in places)
        if ds[0][1] == want:
            ok.append((o, ds[1][0] - ds[0][0]))
    if len(ok) == 1:
        o, margin = ok[0]
        conf = "high" if margin > 250 else "medium"
        return o, conf, "osm_name", f"OSM {o['id']} only '{code}' whose nearest place node is {want} (margin {margin:.0f} m)"
    if len(ok) > 1:
        return None
    return None


def imo_match(row, imo):
    a = re.sub(r"\s+", " ", ascii_(row["raw"]))
    best, score = None, 0
    for o in imo:
        b = re.sub(r"\s+", " ", ascii_(o["addressText"]))
        s = 1.0 if (b in a or a in b) else difflib.SequenceMatcher(None, a, b).ratio()
        if s > score:
            best, score = o, s
    return best if score >= 0.85 else None


def main():
    raw = sys.argv[1] if len(sys.argv) > 1 else "data/raw/galati"
    out = sys.argv[2] if len(sys.argv) > 2 else "data/galati_blocks_geocoded.csv"
    fetch_missing(raw)
    osm, places = load_osm(raw)
    imo = load_imo(os.path.join(raw, "imo360.html"))
    res = []
    for row in parse_list(os.path.join(raw, "galati.html")):
        notes = []
        im = imo_match(row, imo)
        im_pt = (im["lat"], im["lng"]) if im and im["lat"] else None
        if im and im["addressText"].split("bl.")[-1] != row["raw"].split("bl.")[-1] and im["addressText"] != row["raw"]:
            notes.append(f"imo360 text: '{im['addressText']}'")
        m = None if row["source_row"] in MANUAL else osm_match(row, osm, places)
        lat = lon = None
        if m:
            o, conf, src, note = m
            lat, lon, level = o["lat"], o["lon"], "building"
            notes.append(note)
        elif row["source_row"] in MANUAL:
            d = MANUAL[row["source_row"]]
            lat, lon, level, conf, src = d["lat"], d["lon"], d["geo_level"], d["conf"], d["src"]
            notes.append(d["notes"])
        elif im_pt:
            lat, lon = im_pt
            level = "building" if im["placement"] == "building" else "street"
            conf, src = ("medium" if level == "building" else "low"), "imo360"
        else:
            level, conf, src = "none", "", ""
        if im_pt and lat is not None and src != "imo360" and im["placement"] != "building":
            notes.append(f"imo360 has only a street-level point, {hav(lat, lon, *im_pt):.0f} m away")
        elif im_pt and lat is not None and src != "imo360":
            d = hav(lat, lon, *im_pt)
            if d > 150:
                notes.append(f"DISAGREE: imo360 ({im['placement']}) is {d:.0f} m away")
                if conf == "high":
                    conf = "medium"
            else:
                notes.append(f"imo360 ({im['placement']}) agrees, {d:.0f} m")
        elif im:
            notes.append(f"imo360 placement={im['placement']}")
        if row["cls"] is None:
            notes.append("risk class missing in source")
        res.append(dict(source_row=row["source_row"], block_code=row["code"], district=row["district"] or "",
                        address_raw=row["raw"], seismic_class=row["cls"] or "",
                        lat=round(lat, 7) if lat is not None else None, lon=round(lon, 7) if lon is not None else None,
                        geo_level=level, geo_source=src, confidence=conf, notes="; ".join(notes)))
    df = pd.DataFrame(res)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    df.to_csv(out, index=False, encoding="utf-8")
    print(df.groupby(["geo_level", "confidence"]).size().to_string())
    print(f"{len(df)} rows -> {out}")


if __name__ == "__main__":
    main()
