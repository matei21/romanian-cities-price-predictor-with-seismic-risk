"""Build the modelling dataset from the raw scrapes.

Run: python -u scripts/build_dataset.py [--sample200]

Inputs : data/raw/raw_storia.jsonl, data/raw/raw_olx.jsonl (optional),
         data/seismic_buildings.csv, data/galati_blocks_geocoded.csv (optional).
Outputs: data/dataset_final.csv (26 features + target + meta columns, no descriptions),
         data/sample_200.csv with --sample200 (200 random Bucharest ads with site coordinates),
         data/raw/dataset_debug.csv (all intermediate columns, not published).
"""
import argparse
import json
import os
import re
import sys

import numpy as np
import pandas as pd
import shapely
from rapidfuzz import fuzz, process
from unidecode import unidecode

sys.path.insert(0, os.path.dirname(__file__))
import osm_features  # noqa: E402
import text_features  # noqa: E402

RAW = "data/raw"
FEATURES = [
    "surface_util", "rooms", "floor", "total_floors", "compartimentare", "n_bathrooms", "has_balcony",
    "has_parking", "heating",
    "year_band", "is_new_build", "building_type",
    "city", "neighborhood", "dist_city_center",
    "dist_metro", "dist_transit_stop", "dist_supermarket", "n_shops_500m", "n_schools_1km",
    "n_pharmacies_500m", "dist_park",
    "in_seismic_list", "seismic_class", "n_risk_buildings_250m", "n_risk_buildings_1km",
]
META = ["price", "lat", "lon", "geo_precision", "geo_source", "listing_id", "source_site", "url", "scrape_date"]
TARGET = ["price_per_m2"]
RISK_CLASSES = {"RsI", "RsII", "RsIII", "RsIV", "U1", "U2", "U3", "urgenta"}

HEATING = {"urban": "urban", "gas": "gas", "boiler_room": "gas", "electrical": "other", "tiled_stove": "other",
           "other": "other"}
COMPART_OLX = {"decomandat": "detached", "semidecomandat": "semidetached", "nedecomandat": "nondetached",
               "circular": "circular", "vagon": "nondetached"}


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def to_int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def year_band(y):
    if y is None or pd.isna(y):
        return None
    y = int(y)
    if y < 1977:
        return "inainte-de-1977"
    if y < 1990:
        return "1977-1990"
    if y <= 2000:
        return "1990-2000"
    return "dupa-2000"


def storia_floor(v):
    if not v:
        return None
    m = re.search(r"floor_(\d+)", v)
    if m:
        return int(m.group(1))
    return {"ground_floor": 0, "cellar": -1, "floor_higher_10": 11, "garret": None}.get(v)


def parse_storia(ad):
    ch = {c["key"]: c["value"] for c in ad.get("characteristics", [])}
    cur = {c["key"]: c.get("currency") for c in ad.get("characteristics", [])}.get("price")
    tgt = ad.get("target") or {}
    loc = ad.get("location") or {}
    co = loc.get("coordinates") or {}
    rg = [l["name"] for l in (loc.get("reverseGeocoding") or {}).get("locations", [])
          if l.get("locationLevel") in ("district", "residential")]
    extras = tgt.get("Extras_types") or []
    ai = {p["key"]: p["value"] for p in (ad.get("enrichment") or {}).get("aiParamsList", []) or []
          if not p.get("rejected")}
    yb = to_int(ch.get("build_year"))
    return {
        "listing_id": f"storia_{ad['id']}", "source_site": "storia", "url": ad.get("url"),
        "scrape_date": ad.get("_scrape_date"), "city": ad["_city"],
        "title": ad.get("title"), "description": ad.get("description"),
        "price": float(ch["price"]) if ch.get("price") else None, "currency": cur,
        "surface_util": float(ch["m"]) if ch.get("m") else None,
        "rooms": to_int(ch.get("rooms_num")),
        "floor": storia_floor(ch.get("floor_no")), "total_floors": to_int(ch.get("building_floors_num")),
        "compartimentare": (tgt.get("Divisioning_type") or [None])[0],
        "has_balcony": int("balcony" in extras) if extras else None,
        "has_parking": int(any(e in extras for e in ("garage", "parking"))) if extras else None,
        "heating": HEATING.get(ch.get("heating")),
        "year_built": yb, "year_built_ai": to_int(ai.get("build_year")), "year_band_site": None,
        "market": (ad.get("market") or "").lower(),
        "building_type": ch.get("building_type"),
        "lat": co.get("latitude"), "lon": co.get("longitude"),
        "geo_precision": (loc.get("mapDetails") or {}).get("radius"),
        "site_neighborhood": rg[-1] if rg else None,
        "posted_via_olx": ad.get("posted_via_olx", 0), "external_url": None,
    }


def parse_olx(ad):
    p = {x["key"]: x for x in ad.get("params", [])}
    nv = lambda k: (p.get(k) or {}).get("normalizedValue")  # noqa: E731
    fl = nv("floor") or ""
    floor = 0 if fl in ("parter", "floor_0") else (-1 if fl == "demisol" else to_int(re.sub(r"\D", "", fl)) if re.search(r"\d", fl) else None)
    mp = ad.get("map") or {}
    rp = (ad.get("price") or {}).get("regularPrice") or {}
    return {
        "listing_id": f"olx_{ad['id']}", "source_site": "olx", "url": ad.get("url"),
        "scrape_date": ad.get("_scrape_date"), "city": ad["_city"],
        "title": ad.get("title"), "description": ad.get("description"),
        "price": rp.get("value"), "currency": rp.get("currencyCode"),
        "surface_util": float(nv("m")) if nv("m") else None, "rooms": ad.get("_rooms"),
        "floor": floor, "total_floors": None,
        "compartimentare": COMPART_OLX.get(nv("compartimentare")),
        "has_balcony": None, "has_parking": None, "heating": None,
        "year_built": None, "year_built_ai": None, "year_band_site": nv("constructie"),
        "market": "", "building_type": None,
        "lat": mp.get("lat"), "lon": mp.get("lon"),
        "geo_precision": 0 if mp.get("show_detailed") else (mp.get("radius") or 0) * 1000 or None,
        "site_neighborhood": None, "posted_via_olx": 0, "external_url": ad.get("externalUrl"),
    }


def fill_from_text(df):
    tx = pd.DataFrame([text_features.extract(t, d) for t, d in zip(df["title"], df["description"])], index=df.index)
    df = pd.concat([df, tx], axis=1)
    fill = lambda a, b: df[a].where(df[a].notna(), df[b])  # noqa: E731
    df["surface_util"] = fill("surface_util", "txt_surface")
    df["floor"] = fill("floor", "txt_floor")
    df["total_floors"] = fill("total_floors", "txt_total_floors")
    df["compartimentare"] = fill("compartimentare", "txt_compartimentare").fillna("necunoscut")
    df["n_bathrooms"] = df["txt_n_bathrooms"].fillna(1)
    df["has_balcony"] = fill("has_balcony", "txt_has_balcony")
    # Storia Extras_types: balcony missing from the list != no balcony; trust text if it says yes.
    df.loc[df["txt_has_balcony"] == 1, "has_balcony"] = 1
    df["has_balcony"] = df["has_balcony"].fillna(0)
    df["has_parking"] = df[["has_parking", "txt_has_parking"]].max(axis=1).fillna(0)
    df["heating"] = fill("heating", "txt_heating").fillna("necunoscut")
    year = df["year_built"].where(df["year_built"].notna(), df["txt_year"])
    df["year_source"] = np.where(df["year_built"].notna(), "site", np.where(df["txt_year"].notna(), "text", None))
    band = year.map(year_band)
    band = band.where(band.notna(), df["year_band_site"])
    band = band.where(band.notna(), df["txt_year_band"])
    df["year_band"] = band.fillna("necunoscut")
    df["is_new_build"] = ((year >= 2020) | (df["market"] == "primary") | (df["txt_new_build"] == 1)).astype(int)
    df["building_type"] = df["building_type"].fillna("necunoscut")
    return df


def neighborhood_from_text(df):
    """For ads without a usable point (radius > 1 km), look for a known neighbourhood name in title +
    description. Names: Storia neighbourhoods of the city (point = median of their ads) and OSM places.
    A hit moves the point to that neighbourhood with geo_precision = 1500 m."""
    df = df.copy()
    df["geo_source"] = np.where(df["geo_precision"].fillna(99999) <= 1000, "site", "city_centre")
    for city in df["city"].unique():
        st = df[(df["city"] == city) & df["site_neighborhood"].notna() & (df["geo_precision"].fillna(99999) <= 500)]
        cand = st.groupby("site_neighborhood")[["lat", "lon"]].median().reset_index().rename(columns={"site_neighborhood": "name"})
        osm = osm_features.places(city)
        cand = pd.concat([cand, osm[~osm["name"].map(text_features.norm).isin(cand["name"].map(text_features.norm))]])
        cand["key"] = cand["name"].map(text_features.norm).str.replace(r"^(cartier(ul)?|zona) ", "", regex=True)
        cand = cand[cand["key"].str.len() >= 4].sort_values("key", key=lambda s: -s.str.len())
        pats = [(re.compile(r"\b" + re.escape(k) + r"\b"), n, la, lo) for k, n, la, lo in zip(cand["key"], cand["name"], cand["lat"], cand["lon"])]
        for i in df.index[(df["city"] == city) & (df["geo_source"] == "city_centre")]:
            t = text_features.norm(f"{df.at[i, 'title']} {df.at[i, 'description']}")
            for pat, n, la, lo in pats:
                if pat.search(t):
                    df.loc[i, ["site_neighborhood", "lat", "lon", "geo_precision", "geo_source"]] = [n, la, lo, 1500, "text_neighborhood"]
                    break
    print("geo_source:", df["geo_source"].value_counts().to_dict())
    return df


def dedupe(df):
    """Drop Storia ads re-posted from OLX, then near-identical ads (same city/rooms/floor, area +-1 m2,
    price +-2 %, < 100 m apart when both have coordinates). Storia rows are kept over OLX rows."""
    n0 = len(df)
    df = df[df["posted_via_olx"] != 1].copy()
    n1 = len(df)
    df["_rank"] = (df["source_site"] != "storia").astype(int)
    df = df.sort_values(["_rank", "listing_id"]).reset_index(drop=True)
    pts = osm_features.to_metric(df["lat"].fillna(0).values, df["lon"].fillna(0).values)
    drop = set()
    key = [df["city"], df["rooms"].fillna(-1), df["floor"].fillna(-99), df["surface_util"].round(0)]
    for _, g in df.groupby(key):
        if len(g) < 2:
            continue
        idx = list(g.index)
        for a_i, a in enumerate(idx):
            if a in drop:
                continue
            for b in idx[a_i + 1:]:
                if b in drop:
                    continue
                pa, pb = df.at[a, "price"], df.at[b, "price"]
                if not pa or not pb or abs(pa - pb) / max(pa, pb) > 0.02:
                    continue
                na, nb = df.at[a, "site_neighborhood"], df.at[b, "site_neighborhood"]
                same_nb = na is not None and na == nb
                if shapely.distance(pts[a], pts[b]) < 100 or same_nb:
                    drop.add(b)
    print(f"dedupe: {n0} rows -> {n1} without Storia ads re-posted from OLX -> {n1 - len(drop)} without duplicates")
    return df.drop(index=list(drop)).drop(columns="_rank")


def norm_addr(s):
    s = unidecode(str(s or "")).lower()
    s = re.sub(r"\b(strada|str|bulevardul|bd|bdul|b-dul|calea|soseaua|sos|aleea|al|splaiul|intrarea|nr|numarul)\b\.?", " ", s)
    return re.sub(r"[^a-z0-9 ]", " ", re.sub(r"\s+", " ", s)).strip()


def split_addr(a):
    """'Strada X nr. 12-14' -> ('x', 12). Number = first integer after the street name."""
    n = norm_addr(a)
    m = re.match(r"(.*?)\s+(\d{1,4})\b", n)
    return (m.group(1).strip(), int(m.group(2))) if m else (n, None)


def num_range(v):
    nums = [int(x) for x in re.findall(r"\d{1,4}", str(v or ""))]
    if not nums:
        return np.nan, np.nan
    return (nums[0], nums[1]) if len(nums) > 1 and nums[1] > nums[0] and nums[1] - nums[0] <= 10 else (nums[0], nums[0])


def load_seismic():
    frames = []
    if os.path.exists("data/seismic_buildings.csv"):
        frames.append(pd.read_csv("data/seismic_buildings.csv"))
    if os.path.exists("data/galati_blocks_geocoded.csv"):
        g = pd.read_csv("data/galati_blocks_geocoded.csv").assign(city="galati")
        g["seismic_class"] = g["seismic_class"].map(lambda c: f"Rs{c}" if isinstance(c, str) and c in ("I", "II", "III", "IV") else c)
        frames.append(g.rename(columns={"block_code": "block"}))
    if not frames:
        return None
    s = pd.concat(frames, ignore_index=True)
    s = s[s["lat"].notna() & s["lon"].notna()].copy()
    if "street" not in s:
        s["street"] = None
    parsed = s["address_raw"].map(split_addr)
    s["street_norm"] = s["street"].map(lambda x: norm_addr(x) if isinstance(x, str) else None)
    s["street_norm"] = s["street_norm"].where(s["street_norm"].notna(), parsed.str[0])
    num_src = s["number"] if "number" in s else pd.Series(None, index=s.index)
    rng = [num_range(n) if pd.notna(n) else (p[1], p[1]) if p[1] is not None else (np.nan, np.nan)
           for n, p in zip(num_src, parsed)]
    s["num_lo"], s["num_hi"] = [r[0] for r in rng], [r[1] for r in rng]
    return s.reset_index(drop=True)


def add_seismic(df):
    df = df.copy()
    df["in_seismic_list"] = 0
    df["seismic_class"] = "niciuna"
    df["n_risk_buildings_250m"] = np.nan
    df["n_risk_buildings_1km"] = np.nan
    df["seismic_match"] = None
    # Buildings on the lists are old; a listing in a building from 1990+ or a new build cannot be one of them.
    df["_recent"] = (df["year_band"].isin(["1990-2000", "dupa-2000"]) | (df["is_new_build"] == 1)).values
    s = load_seismic()
    if s is None:
        print("no seismic list yet: seismic columns left empty")
        return df
    for city in df["city"].unique():
        sc = s[s["city"] == city].reset_index(drop=True)
        m = (df["city"] == city) & df["lat"].notna()
        if sc.empty or not m.any():
            continue
        lp = osm_features.to_metric(df.loc[m, "lat"].values, df.loc[m, "lon"].values)
        sp = osm_features.to_metric(sc["lat"].values, sc["lon"].values)
        risk = sc["seismic_class"].isin(RISK_CLASSES).values
        ok = (df.loc[m, "geo_precision"].fillna(99999) <= 1000).values
        tree = shapely.STRtree(sp[risk])
        for r, col in ((250, "n_risk_buildings_250m"), (1000, "n_risk_buildings_1km")):
            q = tree.query(lp, predicate="dwithin", distance=r)
            cnt = np.bincount(q[0], minlength=len(lp)).astype(float)
            cnt[~ok] = np.nan
            df.loc[m, col] = cnt
        # exact building: precise coordinates (<= 100 m) and a building-level list point < 25 m away
        bl = (sc.get("geo_level", pd.Series("building", index=sc.index)) == "building").values
        if bl.any():
            tb = shapely.STRtree(sp[bl])
            prec = (df.loc[m, "geo_precision"].fillna(99999) <= 100).values
            q = tb.query(lp, predicate="dwithin", distance=25)
            sub = sc[bl].reset_index(drop=True)
            rows = df.loc[m].index
            for li, si in zip(*q):
                if not prec[li] or df.at[rows[li], "_recent"]:
                    continue
                row = sub.iloc[si]
                d = df.loc[rows[li]]
                y_ok = pd.isna(row.get("year_built")) or pd.isna(d["year_built"]) or abs(row["year_built"] - d["year_built"]) <= 5
                f_ok = pd.isna(row.get("n_floors")) or pd.isna(d["total_floors"]) or abs(row["n_floors"] - d["total_floors"]) <= 1
                if y_ok and f_ok:
                    df.loc[rows[li], ["in_seismic_list", "seismic_class", "seismic_match"]] = [1, row["seismic_class"], "coords"]
        # street + number written in the description: street fuzzy (>= 90), number exact or inside a range
        streets = sc["street_norm"].tolist()
        for i in df.index[(df["city"] == city) & df["txt_address"].notna() & (df["in_seismic_list"] == 0)]:
            if df.at[i, "_recent"]:
                continue
            st, num = split_addr(df.at[i, "txt_address"])
            if not st or num is None:
                continue
            for _, score, j in process.extract(st, streets, scorer=fuzz.token_sort_ratio, score_cutoff=90, limit=20):
                lo, hi = sc.at[j, "num_lo"], sc.at[j, "num_hi"]
                if pd.notna(lo) and lo <= num <= hi:
                    df.loc[i, ["in_seismic_list", "seismic_class", "seismic_match"]] = [1, sc.at[j, "seismic_class"], "address"]
                    break
    return df.drop(columns="_recent")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample200", action="store_true")
    a = ap.parse_args()
    rows = [parse_storia(x) for x in read_jsonl(f"{RAW}/raw_storia.jsonl")]
    rows += [parse_olx(x) for x in read_jsonl(f"{RAW}/raw_olx.jsonl")]
    df = pd.DataFrame(rows)
    print(f"raw rows: {len(df)} ({df['source_site'].value_counts().to_dict()})")
    df = df[(df["currency"].fillna("EUR") == "EUR")]
    df = fill_from_text(df)
    df = df[df["price"].notna() & df["surface_util"].between(12, 400)]
    df["price_per_m2"] = (df["price"] / df["surface_util"]).round(2)
    df = df[df["price_per_m2"].between(300, 15000)]
    df = neighborhood_from_text(df)
    df = dedupe(df)
    df = osm_features.add_features(df)
    near = (df["geo_precision"].fillna(99999) <= 1000) & (df["dist_osm_neighborhood"] <= 1500)
    df["neighborhood"] = df["site_neighborhood"].where(df["site_neighborhood"].notna(),
                                                       df["osm_neighborhood"].where(near))
    df["neighborhood"] = df["neighborhood"].fillna("necunoscut")
    df = add_seismic(df)
    os.makedirs(RAW, exist_ok=True)
    df.drop(columns=["description"]).to_csv(f"{RAW}/dataset_debug.csv", index=False)
    out = df[META + TARGET + FEATURES]
    if a.sample200:
        b = out[(out["city"] == "bucuresti") & (out["geo_source"] == "site")]
        s = b.sample(min(200, len(b)), random_state=0)
        s.to_csv("data/sample_200.csv", index=False)
        print(f"data/sample_200.csv: {len(s)} rows")
    else:
        out.to_csv("data/dataset_final.csv", index=False)
        print(f"data/dataset_final.csv: {len(out)} rows")
    print(out.groupby(["city", "source_site"]).size().to_string())
    print("\nfill rate (non-empty, not 'necunoscut'):")
    for c in FEATURES:
        v = out[c]
        print(f"  {c:24s} {((v.notna()) & (v.astype(str) != 'necunoscut')).mean():6.1%}")


if __name__ == "__main__":
    sys.exit(main())
