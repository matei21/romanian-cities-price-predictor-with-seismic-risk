"""Official seismic-risk building lists (București, Iași, Craiova) -> one geocoded CSV.

Run:
    python -u scripts/seismic_lists.py --amccrs AMCCRS_JSON --iasi IASI_PDF --craiova CRAIOVA_PDF [--no-geocode]

Inputs
  AMCCRS_JSON  Ninja Tables JSON behind https://amccrs-pmb.ro/lista-imobile-2/ (București, list of 06.10.2026)
  IASI_PDF     Primăria Iași "Imobile cu risc seismic", April 2015 (4 sub-tables with different layouts)
  CRAIOVA_PDF  Primăria Craiova list (Wayback copy of 19.01.2026)

Output: data/seismic_buildings.csv, one row per list row (not deduplicated: the same address can appear several
times, e.g. separate "corp" / "scara" entries).

Geocoding: Nominatim (geopy), 1 request / 1.1 s, single process, every answer (misses included) cached in
cache/geocode.json (shared with scripts/seismic_density.py: key = query string, value = [lat, lon, addresstype,
housenumber, osm_class] or null; entries written by seismic_density.py have only the first three). For each address the variants are tried in order and the first building-level hit inside
the city's bounding box wins:
  1. "<street> <nr>, <City>, România"      2. same, without diacritics      3. structured street=/city=
then the best street-level hit among them, then "<street>, <City>, România" (street level).

n_floors = above-ground levels counted from the "regim de înălțime" (P = 1, +nE, +1 for M/Ma mansardă/mezanin;
basements and technical floors not counted); max over the parts when several bodies are listed.
"""
import argparse
import csv
import json
import os
import re
import sys
import time

import pdfplumber
from unidecode import unidecode

CACHE = "cache/geocode.json"
OUT = "data/seismic_buildings.csv"

CITIES = {
    # name in queries, bbox (lat_min, lat_max, lon_min, lon_max), list date
    "bucuresti": ("București", (44.32, 44.57, 25.93, 26.26), "2026-10-06"),
    "iasi": ("Iași", (47.10, 47.23, 27.47, 27.69), "2015-04"),
    "craiova": ("Craiova", (44.23, 44.40, 23.69, 23.91), "2026-01-19"),
}

BUILDING_TYPES = {"building", "house", "amenity", "place", "shop", "office", "tourism", "historic", "leisure",
                  "craft", "healthcare", "man_made", "club", "emergency"}
STREET_TYPES = {"road", "square", "pedestrian", "residential", "living_street", "service", "unclassified",
                "tertiary", "secondary", "primary", "trunk", "footway"}

COLUMNS = ["city", "source_row", "address_raw", "street", "number", "block", "seismic_class", "year_built",
           "n_floors", "is_residential", "lat", "lon", "geo_level", "geo_query", "list_date"]

# ---------------------------------------------------------------- normalisation helpers

END = r"(?:\.\s*|\s+|,\s*)"  # a prefix must be followed by '.', space or ','
PREFIXES = [  # (regex at start of street, replacement); longest alternatives first
    (r"(strapungerea|străpungerea|strapungere|străpungere|strap)" + END, "Străpungerea "),
    (r"(strada|str)" + END, "Strada "),
    (r"(bulevardul|b-dul|bdul|blvd|bld|bd)" + END, "Bulevardul "),
    (r"(calea|cal)" + END, "Calea "),
    (r"(șoseaua|şoseaua|soseaua|șos|şos|sos)" + END, "Șoseaua "),
    (r"(aleea|ale|al)" + END, "Aleea "),
    (r"(splaiul|splaiu|splai|spl)" + END, "Splaiul "),
    (r"(intrarea|intr|int)" + END, "Intrarea "),
    (r"(piața|piaţa|piata|p-ța|p-ta|pța|pta|p)" + END + r"(?=unirii|voievozilor|romana|amzei|garii|unirea|pache)",
     "Piața "),
    (r"(piața|piaţa|piata)\s+", "Piața "),
    (r"(drumul|dr)" + END + r"(?=[a-z]{4})", "Drumul "),
    (r"(pasajul|pasaj|pas)" + END, "Pasajul "),
]


def clean(s):
    s = (s or "").replace("\n", " ").replace("\t", " ")
    s = s.replace("\x93", '"').replace("\x94", '"').replace("\x84", '"').replace("\x96", "-")
    return re.sub(r"\s+", " ", s).strip()


def expand_street(s):
    s = clean(s).strip(" ,.;")
    # "Strada Str.Roma" -> "Str.Roma"
    s = re.sub(r"^(strada|str\.?)\s+(?=str\.)", "", s, flags=re.I)
    for pat, rep in PREFIXES:
        m = re.match(pat, s, flags=re.I)
        if m:
            s = rep + s[m.end():]
            break
    # Craiova writes "Str. Calea X": the street is "Calea X"
    s = re.sub(r"^Strada (Calea|Aleea|Bulevardul|Splaiul|Intrarea|Piața) ", r"\1 ", s, flags=re.I)
    for a, b in ABBR:
        s = re.sub(a, b, s)
    return re.sub(r"\s+", " ", s).strip(" ,.")


ABBR = [  # titles / initials Nominatim does not resolve (mostly Craiova)
    (r"\b(Gral|Gen)\.\s*", "General "), (r"\bArh\.\s*", "Arhitect "), (r"\bCtin\b\.?", "Constantin"),
    (r"\bDr\.\s*(?=[A-ZĂÂÎȘȚŞŢ][a-zăâîșțşţ]+ [A-ZĂÂÎȘȚŞŢ])", "Doctor "),
    (r"\bA\.\s*I\.\s*Cuza\b", "Alexandru Ioan Cuza"), (r"\bN\.\s*Titulescu\b", "Nicolae Titulescu"),
    (r"\bG\.\s*Vaslan\b", "Gheorghe Vaslan"), (r"\bI\.\s*Ghe\.\s*Duca\b", "Ion Gheorghe Duca"),
]


def first_number(s):
    m = re.match(r"\s*(\d+)\s?(bis\b|[A-Za-z](?![A-Za-z]))?", s or "")
    return (m.group(1) + (m.group(2) or "")) if m else ""


def fix_lost_dash(nr):
    """Iași PDF lost the '-' of ranges: '5054' -> '50-54', '128130A' -> '128-130A' (halves, a<b, same parity)."""
    m = re.fullmatch(r"(\d{4}|\d{6})([A-Z]*)", nr)
    if not m:
        return nr
    d = m.group(1)
    a, b = d[: len(d) // 2], d[len(d) // 2:]
    if not b.startswith("0") and int(a) < int(b) and int(a) % 2 == int(b) % 2:
        return f"{int(a)}-{int(b)}{m.group(2)}"
    return nr


def year_of(s):
    for y in re.findall(r"(?<!\d)(1[6-9]\d\d|20[0-2]\d)(?!\d)", s or ""):
        return y
    return ""


def n_floors_of(regim):
    best = None
    regim = re.sub(r"tr[\d\-,]+", "", regim or "")
    for part in re.split(r"[;/]|corp|colegiul|opera|sala|cantina", regim, flags=re.I):
        toks = [t.strip() for t in part.split("+") if t.strip()]
        if not toks:
            continue
        has_p = any(re.fullmatch(r"P\w*", t, flags=re.I) and not t.lower().startswith("pod") for t in toks)
        nums = [int(n) for t in toks if not re.match(r"(S|D|Et|Pod)", t, flags=re.I)
                for n in re.findall(r"(\d+)", t)]
        has_e = any(re.match(r"E(?!t)", t) for t in toks)
        up = max(nums) if nums else (1 if has_e else 0)
        m = 1 if any(re.fullmatch(r"M[ap]?", t, flags=re.I) for t in toks) else 0
        if has_p or up:
            n = (1 if has_p else 0) + up + m
            best = n if best is None else max(best, n)
    return "" if best is None else str(best)


def worst(classes):
    order = ["urgenta", "RsI", "U1", "RsII", "U2", "RsIII", "U3", "RsIV", "consolidat", "neincadrat"]
    classes = [c for c in classes if c]
    return min(classes, key=order.index) if classes else "neincadrat"


def rec(city, source_row, raw, street, number, block, cls, year="", floors="", resid=""):
    return {"city": city, "source_row": source_row, "address_raw": clean(raw), "street": expand_street(street),
            "number": number, "block": clean(block).strip(" ,"), "seismic_class": cls, "year_built": year,
            "n_floors": floors, "is_residential": resid, "list_date": CITIES[city][2]}


# ---------------------------------------------------------------- București (AMCCRS)

def bucuresti_class(s):
    s = unidecode(s or "").lower()
    if "urgenta" in s and not s.startswith("neincadrat"):
        return "urgenta"
    if "neincadrat" in s:
        return "neincadrat"
    if "consolid" in s:
        return "consolidat"
    m = re.search(r"rs\s*(iv|iii|ii|i)\b", s)
    return {"i": "RsI", "ii": "RsII", "iii": "RsIII", "iv": "RsIV"}[m.group(1)] if m else ""


def parse_bucuresti(path):
    out = []
    for i, r in enumerate(json.load(open(path, encoding="utf-8"))):
        v = r["value"]
        adresa, nr = clean(v.get("adresa")), clean(v.get("nr"))
        street = re.sub(r"\(.*?\)|\(.*$", "", adresa)
        m = re.search(r"\bnr\.?\s*(.*)$", street, flags=re.I)
        if m:  # "Calea Moșilor nr. 131(corp A)", "Strada BIBESCU VODA nr. 24; corp A; sector 4"
            nr = nr or m.group(1)
            street = street[: m.start()]
        street = re.split(r";|<br>|\s/\s|,|\scol[tț]\s", street, flags=re.I)[0]
        if nr and not nr[0].isdigit():  # "Nr. 5 (corp B)", "B-dul Dacia nr. 57 fost nr. 11", "(fost nr. 75A)"
            m = re.search(r"(?<!fost )\bnr\.?\s*(?=\d)", nr, flags=re.I)
            nr = nr[m.end():] if m else ""
        number = first_number(nr)
        rng = re.match(r"\s*(\d+[A-Za-z]?)\s*[÷\-]\s*(\d+[A-Za-z]?)", nr)
        if rng:
            number = f"{rng.group(1)}-{rng.group(2)}"
        blk = re.search(r"\b(?:bloc|bl\.)\s*([\w\-]+)", nr + " " + adresa + " " + v.get("sector", ""), flags=re.I)
        apts = clean(v.get("numardeapartamente"))
        resid = "1" if apts.isdigit() and int(apts) > 0 else ""
        out.append(rec("bucuresti", v.get("nrcrt") or str(i + 1), f"{adresa} nr. {nr}" if nr else adresa,
                       street, number, blk.group(1) if blk else "", (bucuresti_class(v.get("ultimaincadrareinclasaderisc"))
                                                              or bucuresti_class(v.get("observatii"))),
                       year_of(v.get("anulconstruirii")), n_floors_of(v.get("regimuldeinaltime")), resid))
    return out


# ---------------------------------------------------------------- Iași

IASI_FIX = [  # characters/words lost by the PDF text layer (ș/Ș glyphs missing, ț/Ț mis-mapped)
    ("Ń", "ț"), ("ł", "Ț"), ("PŃa", "Piața"), ("Pța", "Piața"),
    (r"\bos\.?\s", "Șos. "), (r"\bMuatini\b", "Mușatini"), (r"\btefan\b", "Ștefan"), (r"\bi Sfînt\b", "și Sfânt"),
    (r"\bchiopu\b", "Șchiopu"), (r"\bontu\b", "Șontu"), (r"\bSt cel Mare\b", "Ștefan cel Mare"),
    (r"\bCuzaVoda\b", "Cuza Vodă"), (r"\bV, Lupu\b", "V. Lupu"), (r"\bV\.L Lupu\b", "V. Lupu"),
]
IASI_ABBR = [  # first-name initials -> full street names (Nominatim matches whole words)
    (r"\bA\.\s*Panu\b", "Anastasie Panu"), (r"\bT\.\s*Vladimirescu\b", "Tudor Vladimirescu"),
    (r"\bC\.\s*Negri\b", "Costache Negri"), (r"\bD\.\s*Cantemir\b", "Dimitrie Cantemir"),
    (r"\bI\.\s*Creanga\b", "Ion Creangă"), (r"\bP\.\s*Ispirescu\b", "Petre Ispirescu"),
    (r"\bV\.\s*Lupu\b", "Vasile Lupu"), (r"\bV\.?\s*Alecsandri\b", "Vasile Alecsandri"),
    (r"\bN\.\s*Iorga\b", "Nicolae Iorga"), (r"\bN\.\s*Gane\b", "Nicolae Gane"), (r"\bSf\.\s*Lazar\b", "Sfântul Lazăr"),
    (r"\bP\.\s*Unirii\b", "Piața Unirii"), (r"\bDr\.\s*Savuni\b", "Doctor Savini"),
    (r"^Bld\.?\s*Carol\b", "Bulevardul Carol I"), (r"^bdul Carol\b", "Bulevardul Carol I"),
    (r"^Strap\.\s*Stefan cel Mare", "Strada Ștefan cel Mare și Sfânt"),
]


def iasi_text(s):
    s = clean(s)
    for a, b in IASI_FIX + IASI_ABBR:
        s = re.sub(a, b, s)
    return s


def iasi_class(s):
    s = clean(s).replace(" ", "")
    if not s:
        return "neincadrat"
    if "GradulI" in s:
        return "RsI"
    if s in ("1", "2", "3", "4"):
        return ["RsI", "RsII", "RsIII", "RsIV"][int(s) - 1]
    cl = [f"U{n}" for n in re.findall(r"U(\d)", s)] + [["RsI", "RsII", "RsIII", "RsIV"][int(n) - 1]
                                                      for n in re.findall(r"R(\d)", s)]
    return worst(cl)


def split_iasi_address(text):
    """'Al Decebal 13A, A7' -> (street, number, block); 'Str. Cuza Voda nr. 9-11' -> ..."""
    t = iasi_text(text)
    m = re.search(r"\bnr\.?\s*([\d][\w\-°]*)", t)
    if m:
        street, number, block = t[: m.start()], m.group(1).rstrip("°"), t[m.end():]
    else:
        m = re.search(r"[ ,](\d[\dA-Za-z\-]*)(?=$|[ ,])", t)
        if not m:
            return t, "", ""
        street, number, block = t[: m.start()], m.group(1), t[m.end():]
    block = re.sub(r"^[\s,]*(bl\.?|bloc)?\s*", "", block, flags=re.I)
    return street.strip(" ,"), fix_lost_dash(number), block


def parse_iasi(path):
    out, fmt, k = [], None, 0
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for t in page.extract_tables():
                for row in t:
                    row = [clean(c) if c is not None else None for c in row]
                    head = " ".join(c or "" for c in row).lower()
                    if "obiectiv" in head:
                        fmt = "A"; continue
                    if "adresa imobil" in head:
                        fmt = "B"; continue
                    if row[0] == "Bloc":
                        fmt = "C1" if row[2] is None else "C2"; continue
                    if row[:4] in (["0", "1", "2", "3"], ["1", "2", "3", "4"]) or not any(row[1:4]):
                        continue
                    k += 1
                    if fmt == "A" and len(row) == 4:
                        if not row[1]:
                            continue
                        street, nr, blk = split_iasi_address(row[1])
                        out.append(rec("iasi", f"A{k}", row[1], street, nr, blk, iasi_class(row[3]),
                                       resid="1" if blk else ""))
                    elif fmt == "B" and len(row) == 4:
                        raw, cls = row[1], row[3]
                        if cls is None:  # merged cell: '2007 R3'
                            cls = row[2].split()[-1]
                        out.append(rec("iasi", f"B{k}", raw, *parse_iasi_b(raw), iasi_class(cls), resid="1"))
                    elif fmt in ("C1", "C2") and len(row) == 6:
                        blk = row[0]
                        street = row[1] if fmt == "C1" else row[2]
                        sc = "" if fmt == "C1" else row[1]
                        nr = (row[3] or "").replace("]", "1")
                        if not nr:
                            street, nr, _ = split_iasi_address(street)
                        street = iasi_text(street)
                        raw = f"Bloc {blk}{', sc. ' + sc if sc else ''}, {row[1] if fmt == 'C1' else row[2]} {row[3]}"
                        out.append(rec("iasi", f"C{k}", raw, street, fix_lost_dash(nr), blk, iasi_class(row[5]),
                                       resid="1"))
    return out


def parse_iasi_b(raw):
    """'Bloc J6, Al Musatini 1' / 'Bloc C3 str. Codrescu nr 9' / 'Bloc Macazului 1' / 'Bloc B1 Codrescu'."""
    s = iasi_text(raw)
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"^Bloc\s*", "", s)
    s = re.sub(r"\bB,CSt\b", "B,C, Ștefan", s).replace("Guliver/A, B,C, Ștefan", "Guliver/A+B+C, Ștefan")
    s = re.sub(r"\bsc\.?\s*[A-F](,[A-F])*\b|\bsc\s*[A-F]+\b", "", s).strip(" ,")
    m = re.search(r"\s(str\.|bd\.|bdul|Șos\.|Piața)\s*", s)
    if "," in s and (not m or s.index(",") < m.start()):
        blk, addr = s.split(",", 1)
    elif m:
        blk, addr = s[: m.start()], s[m.start():]
    else:
        tok = s.split(" ", 1)
        if len(tok) == 2 and re.search(r"\d", tok[0]) and re.search(r"[A-Za-z]", tok[0]):
            blk, addr = tok
        else:
            blk, addr = "", s
    addr = re.sub(r"^\s*str\.\s*", "", addr.strip())
    street, nr, _ = split_iasi_address(addr)
    return street, nr, blk.strip()


# ---------------------------------------------------------------- Craiova

def parse_craiova(path):
    out = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for t in page.extract_tables():
                for row in t:
                    if not (row[0] and row[0].strip().isdigit()):
                        continue
                    row = [clean(c) for c in row]
                    adr, regim, dest, year = row[2], row[3], row[4], row[5]
                    cls = worst([c for c, v in zip(["RsI", "RsII", "RsIII", "RsIV"], row[6:10]) if v])
                    a = re.sub(r"\(.*?\)", "", adr)
                    a = re.sub(r"^(B-dul\.?),", r"\1", a)
                    m = re.search(r"[, ]\s*nr\.?\s*(\d+)(?:\s?([A-Z])(?![A-Za-z.]))?", a)
                    nr = m.group(1) + (m.group(2) or "") if m else ""
                    street = re.split(r",|\bnr\b|\bbl\.", a)[0]
                    if not m and re.search(r"\s[A-Z]$", street):  # "str. Gheorghe Vaslan A"
                        street = street[:-2]
                    blk = re.search(r"\b(?:bl\.|bloc)\s*(?:nr\.\s*)?([\w/]+(?: [A-Z]\d+\b)?)", a + " | " + dest,
                                    flags=re.I)
                    blk = blk.group(1) if blk and blk.group(1).lower() != "locuinte" else ""
                    resid = "1" if re.search(r"bloc|\bbl\.|locuin|apartament", unidecode(dest), flags=re.I) else "0"
                    out.append(rec("craiova", row[0], adr, street, nr, blk, cls, year_of(year), n_floors_of(regim),
                                   resid))
    return out


# ---------------------------------------------------------------- geocoding

class Geocoder:
    def __init__(self, enabled):
        self.cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
        self.enabled, self.new, self.errors, self.t0 = enabled, 0, 0, time.time()
        if enabled:
            from geopy.extra.rate_limiter import RateLimiter
            from geopy.geocoders import Nominatim
            self.nom = Nominatim(user_agent="proiect-universitar-eda", timeout=30)
            self.geocode = RateLimiter(self.nom.geocode, min_delay_seconds=1.1, max_retries=3,
                                       error_wait_seconds=15, swallow_exceptions=False)

    def save(self):
        os.makedirs("cache", exist_ok=True)
        disk = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
        disk.update(self.cache)  # merge: never drop entries written by another script meanwhile
        self.cache = disk
        tmp = CACHE + ".tmp"
        json.dump(disk, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, CACHE)

    def query(self, key, q, city):
        if key in self.cache:
            return self.cache[key]
        if not self.enabled:
            return "PENDING"
        lat0, lat1, lon0, lon1 = CITIES[city][1]
        try:
            loc = self.geocode(q, addressdetails=True, viewbox=[(lat0, lon0), (lat1, lon1)], bounded=True)
        except Exception as e:  # network / HTTP error: do not cache, report
            self.errors += 1
            print(f"  ! error for {key!r}: {e}", flush=True)
            return None
        val = None if loc is None else [loc.latitude, loc.longitude, loc.raw.get("addresstype"),
                                        (loc.raw.get("address") or {}).get("house_number"), loc.raw.get("class")]
        self.cache[key] = val
        self.new += 1
        if self.new % 50 == 0:
            self.save()
            print(f"  .. {self.new} new queries, {self.errors} errors, {time.time() - self.t0:.0f}s", flush=True)
        return val


def level(val, city):
    if not val or val == "PENDING":
        return None
    lat0, lat1, lon0, lon1 = CITIES[city][1]
    if not (lat0 <= val[0] <= lat1 and lon0 <= val[1] <= lon1):
        return None
    if (len(val) > 3 and val[3]) or val[2] in BUILDING_TYPES:
        return "building"
    if len(val) > 4:  # new entries carry the OSM class: only a highway is a street-level answer
        return "street" if val[4] == "highway" or val[2] in ("road", "square") else None
    if val[2] in STREET_TYPES:  # entries cached by seismic_density.py (no class stored)
        return "street"
    return None


def geocode_address(g, city, street, number):
    cname = CITIES[city][0]
    variants = []
    if number:
        num = re.match(r"\d+(?:[A-Za-z](?![A-Za-z]))?", number).group(0)
        q = f"{street} {num}, {cname}, România"
        variants.append((q, q))
        if unidecode(q) != q:
            variants.append((unidecode(q), unidecode(q)))
        sq = {"street": f"{num} {street}", "city": cname, "country": "România"}
        variants.append(("S|" + json.dumps(sq, ensure_ascii=False, sort_keys=True), sq))
    street_hit = None
    for key, q in variants:
        val = g.query(key, q, city)
        lv = level(val, city)
        if lv == "building":
            return val, "building", key
        if lv == "street" and street_hit is None:
            street_hit = (val, "street", key)
    if street_hit:
        return street_hit
    q = f"{street}, {cname}, România"
    val = g.query(q, q, city)
    if level(val, city):  # a building hit on a bare street name is still only street-level info
        return val, "street", q
    q2 = unidecode(q)
    if q2 != q:
        val = g.query(q2, q2, city)
        if level(val, city):
            return val, "street", q2
    return None, "none", ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--amccrs", required=True)
    ap.add_argument("--iasi", required=True)
    ap.add_argument("--craiova", required=True)
    ap.add_argument("--no-geocode", action="store_true", help="parse only, use cached coordinates")
    a = ap.parse_args()

    rows = parse_bucuresti(a.amccrs) + parse_iasi(a.iasi) + parse_craiova(a.craiova)
    print(f"parsed {len(rows)} rows", flush=True)
    g = Geocoder(not a.no_geocode)
    done = {}
    uniq = sorted({(r["city"], r["street"], r["number"]) for r in rows}, key=lambda x: (x[0] != "craiova", x[0] != "iasi", x))
    print(f"{len(uniq)} unique addresses, {len(g.cache)} cached queries", flush=True)
    try:
        for i, (city, street, number) in enumerate(uniq):
            done[(city, street, number)] = geocode_address(g, city, street, number)
            if (i + 1) % 100 == 0:
                print(f"  address {i + 1}/{len(uniq)}", flush=True)
    finally:
        if g.enabled:
            g.save()
    for r in rows:
        val, lv, q = done[(r["city"], r["street"], r["number"])]
        r.update(lat=f"{val[0]:.6f}" if val else "", lon=f"{val[1]:.6f}" if val else "", geo_level=lv, geo_query=q)
    os.makedirs("data", exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {OUT}: {len(rows)} rows; {g.new} new queries, {g.errors} errors", flush=True)


if __name__ == "__main__":
    sys.exit(main())
