"""OpenStreetMap features for listings (imported by build_dataset.py).

One combined Overpass query per city (cached by osmnx in cache/osmnx), then all distances/counts
are computed locally in a metric CRS (UTM 35N, EPSG:32635, which covers all 4 cities).
"""
import os

import geopandas as gpd
import numpy as np
import osmnx as ox
import pandas as pd
import shapely

ox.settings.use_cache = True
ox.settings.cache_folder = "cache/osmnx"
ox.settings.requests_timeout = 600
ox.settings.http_user_agent = "proiect-universitar-eda (osmnx)"
# On 28 dec. 2026 the lz4 backend of overpass-api.de timed out from our network; z worked.
ox.settings.overpass_url = os.environ.get("OVERPASS_URL", "https://z.overpass-api.de/api")

CRS = "EPSG:32635"
PLACES = {
    "bucuresti": "Municipiul București, România",
    "craiova": "Craiova, Dolj, România",
    "galati": "Galați, România",
    "iasi": "Iași, România",
}
# Fixed city-centre points (lat, lon), reported in the paper.
CENTRES = {
    "bucuresti": (44.4355, 26.1025),  # Piața Universității
    "craiova": (44.3190, 23.7967),  # Piața Mihai Viteazul
    "galati": (45.4353, 28.0480),  # Primăria / Str. Domnească
    "iasi": (47.1650, 27.5800),  # Piața Unirii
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


def _col(f, col, vals=None):
    if col not in f.columns:
        return pd.Series(False, index=f.index)
    return f[col].notna() if vals is None else f[col].isin(vals)


def load_city(city):
    f = ox.features_from_place(PLACES[city], TAGS).to_crs(CRS)
    pts = f.geometry.representative_point()
    groups = {
        "metro": _col(f, "station", ["subway"]) | _col(f, "railway", ["subway_entrance"]),
        "transit": _col(f, "highway", ["bus_stop"]) | _col(f, "railway", ["tram_stop"]),
        "supermarket": _col(f, "shop", ["supermarket"]),
        "shop": _col(f, "shop"),
        "school": _col(f, "amenity", ["school", "kindergarten"]),
        "pharmacy": _col(f, "amenity", ["pharmacy"]),
    }
    out = {k: np.array(pts[m].values) for k, m in groups.items()}
    parks = f[_col(f, "leisure", ["park"])].geometry
    out["park"] = np.array(parks[parks.geom_type.isin(["Polygon", "MultiPolygon"])].boundary.values)
    pl = f[_col(f, "place", ["suburb", "neighbourhood", "quarter"])]
    pl = pl[pl.geometry.geom_type == "Point"]
    out["place_pts"] = np.array(pl.geometry.values)
    out["place_names"] = pl["name"].fillna("").to_numpy() if "name" in pl else np.array([""] * len(pl))
    return out


def places(city):
    """OSM neighbourhood names with their point (lat, lon)."""
    o = load_city(city)
    g = gpd.GeoSeries(o["place_pts"], crs=CRS).to_crs("EPSG:4326")
    return pd.DataFrame({"name": o["place_names"], "lat": g.y.values, "lon": g.x.values})


def _nearest(geoms, pts):
    if len(geoms) == 0:
        return np.full(len(pts), np.nan), np.full(len(pts), -1)
    tree = shapely.STRtree(geoms)
    idx = tree.nearest(pts)
    return shapely.distance(pts, geoms[idx]), idx


def _count(geoms, pts, r):
    if len(geoms) == 0:
        return np.zeros(len(pts), dtype=int)
    q = shapely.STRtree(geoms).query(pts, predicate="dwithin", distance=r)
    return np.bincount(q[0], minlength=len(pts))


def to_metric(lat, lon):
    return gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs="EPSG:4326").to_crs(CRS).values


def add_features(df):
    """df has city, lat, lon. Returns df with OSM columns + osm_neighborhood (nearest OSM place)."""
    df = df.copy()
    cols = ["dist_city_center", "dist_metro", "dist_transit_stop", "dist_supermarket", "n_shops_500m",
            "n_schools_1km", "n_pharmacies_500m", "dist_park", "osm_neighborhood", "dist_osm_neighborhood"]
    for c in cols:
        df[c] = np.nan
    df["osm_neighborhood"] = df["osm_neighborhood"].astype(object)
    for city in df["city"].unique():
        # coordinates with a radius > 2 km are only the city centre: no OSM features for them
        m = (df["city"] == city) & df["lat"].notna() & df["lon"].notna() & (df["geo_precision"].fillna(0) <= 2000)
        if not m.any():
            continue
        o = load_city(city)
        pts = to_metric(df.loc[m, "lat"].values, df.loc[m, "lon"].values)
        centre = to_metric([CENTRES[city][0]], [CENTRES[city][1]])[0]
        df.loc[m, "dist_city_center"] = shapely.distance(pts, centre)
        if city == "bucuresti":
            df.loc[m, "dist_metro"] = _nearest(o["metro"], pts)[0]
        df.loc[m, "dist_transit_stop"] = _nearest(o["transit"], pts)[0]
        df.loc[m, "dist_supermarket"] = _nearest(o["supermarket"], pts)[0]
        df.loc[m, "n_shops_500m"] = _count(o["shop"], pts, 500)
        df.loc[m, "n_schools_1km"] = _count(o["school"], pts, 1000)
        df.loc[m, "n_pharmacies_500m"] = _count(o["pharmacy"], pts, 500)
        df.loc[m, "dist_park"] = _nearest(o["park"], pts)[0]
        d, i = _nearest(o["place_pts"], pts)
        df.loc[m, "osm_neighborhood"] = [o["place_names"][j] if j >= 0 else None for j in i]
        df.loc[m, "dist_osm_neighborhood"] = d
    for c in cols:
        if c.startswith("dist_"):
            df[c] = df[c].round(0)
    return df
