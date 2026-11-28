"""ทดสอบชั้น serving: sql/serving/community_priority.sql + function/publish_function + function/api_function

Athena จำลองด้วย DuckDB (percent_rank / rank / window เหมือนกัน) ไม่ต้องใช้ AWS
"""
import base64
import gzip
import importlib.util
import json
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

ROOT = Path(__file__).resolve().parents[1]


def _mod(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pub = _mod("publish_fn", "function/publish_function/lambda_function.py")
api = _mod("api_fn", "function/api_function/lambda_function.py")

COLS = ("community_id TEXT, year INT, radius_m INT, period TEXT, zone_type TEXT, lst_mean DOUBLE, lst_p90 DOUBLE, "
        "lst_valid_pixel_ratio DOUBLE, lst_n_scenes BIGINT, ndvi_mean DOUBLE, green_ratio DOUBLE, "
        "ndvi_valid_pixel_ratio DOUBLE, ndvi_n_scenes BIGINT, builtup_pct DOUBLE, building_count BIGINT, updated_at TIMESTAMP")
# ชุมชน A ร้อนสุด เขียวน้อยสุด อาคารแน่นสุด -> อันดับ 1 / C ตรงข้าม -> อันดับท้าย
ROWS = [("A", 45.0, 0.10, 70.0), ("B", 40.0, 0.25, 40.0), ("C", 35.0, 0.45, 15.0)]


def serving_rows(extra_sql=""):
    con = duckdb.connect()
    con.execute("CREATE SCHEMA ronnai_curated")
    con.execute(f"CREATE TABLE ronnai_curated.community_metrics ({COLS})")
    for cid, lst, ndvi, bu in ROWS:
        for period in ("ANNUAL", "06"):
            con.execute("INSERT INTO ronnai_curated.community_metrics VALUES "
                        "(?, 2025, 200, ?, 'voronoi', ?, ?, 1.0, 5, ?, 0.3, 1.0, 8, ?, 100, now())",
                        [cid, period, lst, lst + 2, ndvi, bu])
    if extra_sql:
        con.execute(extra_sql)
    cur = con.execute(pub.render_sql())
    cols = [d[0] for d in cur.description]
    return [{c: (None if v is None else str(v)) for c, v in zip(cols, r)} for r in cur.fetchall()]


def by_key(rows, period="ANNUAL"):
    return {r["community_id"]: r for r in map(pub.coerce, rows) if r["period"] == period}


def test_priority_order_and_tiers():
    r = by_key(serving_rows())
    assert [r[c]["priority_rank"] for c in "ABC"] == [1, 2, 3]
    assert r["A"]["priority_score"] == 100.0 and r["A"]["tier"] == "high"
    assert r["C"]["priority_score"] == 0.0 and r["C"]["tier"] == "low"
    assert r["B"]["tier"] == "moderate"


def test_cloudy_month_is_nodata_not_ranked():
    rows = serving_rows("UPDATE ronnai_curated.community_metrics SET lst_valid_pixel_ratio = 0.1 "
                        "WHERE community_id = 'A' AND period = '06'")
    june = by_key(rows, "06")
    assert june["A"]["tier"] == "nodata" and june["A"]["priority_rank"] is None and june["A"]["lst_mean"] is None
    assert june["B"]["priority_rank"] == 1 and june["B"]["n_ranked"] == 2      # จัดอันดับเฉพาะที่ค่าครบ


def square(cx, cy, d):
    return {"type": "Polygon", "coordinates": [[[cx - d, cy - d], [cx + d, cy - d], [cx + d, cy + d],
                                                [cx - d, cy + d], [cx - d, cy - d]]]}


def test_build_serving_links_buildings_to_zones_and_names():
    zones = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"﻿community_id": "A", "radius_m": r}, "geometry": square(100.0, 13.0, d)}
        for r, d in ((150, 0.001), (300, 0.003))]}
    bld = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"bldg_id": "in150", "floors": 2.0, "height_m": 6.4},
         "geometry": square(100.0, 13.0, 0.0001)},
        {"type": "Feature", "properties": {"bldg_id": "in300", "floors": 7.0},
         "geometry": square(100.002, 13.0, 0.0001)},
        {"type": "Feature", "properties": {"bldg_id": "out"}, "geometry": square(101.0, 14.0, 0.0001)}]}
    master = {"A": {"community_id": "A", "name": "ชุมชน A", "district": "หลักสี่"}}
    files = pub.build_serving(serving_rows(), zones, bld, "q1", master=master)
    get = lambda k: json.loads(files["serving/" + k][0])  # noqa: E731
    meta = get("meta.json")
    assert meta["counts"] == {"metric_rows": 6, "communities": 3, "zones": 2, "buildings": 3, "buildings_unassigned": 1}
    a = next(c for c in get("communities.json")["items"] if c["community_id"] == "A")
    assert a["name"] == "ชุมชน A" and a["ref_buildings"] == 2 and a["tall_buildings"] == 1
    assert abs(a["lon"] - 100.0) < 1e-6 and abs(a["lat"] - 13.0) < 1e-6
    props = {f["properties"]["bldg_id"]: f["properties"] for f in get("buildings/all.geojson")["features"]}
    assert props["in150"]["zone_radius_m"] == 150 and props["in300"]["zone_radius_m"] == 300
    assert props["in300"]["height_m"] == pytest.approx(22.4)                   # ไม่มีความสูง -> ชั้น × 3.2 ม.
    assert props["out"]["community_id"] is None
    assert len(get("buildings/A.geojson")["features"]) == 2


# ---------------------------------------------------------------- API
@pytest.fixture
def store(monkeypatch):
    files = pub.build_serving(serving_rows(), None, None, "q1", master={})
    data = {k[len("serving/"):]: json.loads(v[0]) for k, v in files.items()}
    monkeypatch.setattr(api, "load", lambda key: data.get(key))
    return data


def call(path, q=None, headers=None):
    r = api.lambda_handler({"rawPath": path, "queryStringParameters": q, "headers": headers or {},
                            "requestContext": {"http": {"method": "GET"}}}, None)
    body = r.get("body") or ""
    if r.get("isBase64Encoded"):
        body = gzip.decompress(base64.b64decode(body)).decode("utf-8")
    return r["statusCode"], (json.loads(body) if body else None), r


def test_api_lists_ranked_communities(store):
    code, body, _ = call("/communities", {"radius": "200"})
    assert code == 200 and body["period"] == "ANNUAL" and body["year"] == 2025
    assert [i["community_id"] for i in body["items"]] == ["A", "B", "C"]
    assert body["tiers"] == {"high": 1, "moderate": 1, "low": 1}


def test_api_single_community_has_monthly_series(store):
    code, body, _ = call("/communities/A", {"radius": "200", "period": "6"})
    assert code == 200 and body["period"] == "06" and body["current"]["period"] == "06"
    assert [s["period"] for s in body["series"]] == ["06", "ANNUAL"]


def test_api_errors_and_gzip(store, monkeypatch):
    assert call("/communities/ZZ")[0] == 404
    assert call("/communities", {"radius": "abc"})[0] == 400
    assert call("/data/buildings.geojson", {"community": "../x"})[0] == 400
    assert call("/nope")[0] == 404
    monkeypatch.setattr(api, "GZIP_MIN_BYTES", 0)
    code, body, raw = call("/communities", {"radius": "200"}, {"accept-encoding": "gzip"})
    assert code == 200 and raw["headers"]["Content-Encoding"] == "gzip" and body["count"] == 3


def test_api_503_before_first_publish(monkeypatch):
    monkeypatch.setattr(api, "load", lambda key: None)
    assert call("/meta")[0] == 503
    assert call("/health")[0] == 200
