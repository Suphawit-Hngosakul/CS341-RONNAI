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
    assert meta["counts"] == {"metric_rows": 9, "communities": 3, "zones": 2, "buildings": 3, "buildings_unassigned": 1}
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
    assert [s["period"] for s in body["series"]] == ["06", "RAINY", "ANNUAL"]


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


# ---------------------------------------------------------------- กริด 90 ม.
GRID_HEADER = ("cell_id,period_type,period,year,grid_size_m,lst_mean,lst_valid_ratio,lst_scenes,"
               "ndvi_mean,ndbi_mean,s2_valid_ratio,s2_scenes,builtup_pct")


def test_grid_contract_keeps_cloudy_lst_rows(tmp_path):
    """LST นอก 15-70°C ใน grid เป็นแค่ WARN (NDVI/NDBI ของแถวยังใช้ได้) ส่วนค่าที่ผิดจริงยังถูกกัก"""
    import sys
    sys.path.insert(0, str(ROOT / "jobs"))
    import validate_gate as gate
    rows = ["g1_1,annual,ANNUAL,2025,90,40.1,1.0,20,0.30,-0.10,1.0,40,35.0",
            "g1_1,season,HOT,2025,90,43.0,1.0,6,0.25,-0.05,1.0,12,35.0",
            "g1_1,scene,2025-03-14,2025,90,44.2,0.9,1,0.24,-0.04,0.8,2,35.0",
            "g1_1,month,06,2025,90,9.5,0.6,3,0.45,-0.20,0.8,4,35.0",     # เมฆหลงเหลือ -> WARN
            "g1_2,month,06,2025,90,,0.0,3,0.40,-0.15,0.7,4,10.0",        # เมฆบังทั้งช่อง
            "g1_3,month,06,2025,90,38.0,1.0,3,1.70,-0.15,0.7,4,10.0",    # NDVI > 1 -> กัก
            "g1_4,month,13,2025,90,38.0,1.0,3,0.40,-0.15,0.7,4,10.0",    # period ผิดรูปแบบ -> กัก
            "g1_5,weekly,2025-03-14,2025,90,38.0,1.0,3,0.40,-0.15,0.7,4,10.0"]  # period_type ผิด -> กัก
    data = ("\n".join([GRID_HEADER, *rows]) + "\n").encode()
    rep = gate.gate_batch(gate.LocalStore(tmp_path / "lake"), {}, source="grid", year=2025, batch_id="grid_2025_t",
                          data=data, file_name="grid_2025.csv", log_dir=tmp_path / "logs")
    assert rep["status"] == "PARTIAL" and rep["passed"] == 5 and rep["quarantined"] == 3
    assert "lst_mean between 15 and 70" in {w["rule"] for w in rep["warnings"]}
    rules = {v["rule"] for v in rep["violations"]}
    assert any(r.startswith("period matches") for r in rules) and "ndvi_mean between -1 and 1" in rules


def grid_serving_rows():
    con = duckdb.connect()
    con.execute("CREATE SCHEMA ronnai_trusted")
    con.execute("CREATE TABLE ronnai_trusted.grid (cell_id TEXT, period TEXT, year INT, grid_size_m BIGINT, "
                "lst_mean DOUBLE, lst_valid_ratio DOUBLE, lst_scenes BIGINT, ndvi_mean DOUBLE, ndbi_mean DOUBLE, "
                "s2_valid_ratio DOUBLE, s2_scenes BIGINT, builtup_pct DOUBLE)")
    con.executemany("INSERT INTO ronnai_trusted.grid VALUES (?, ?, 2025, 90, ?, ?, 3, ?, ?, 1.0, 9, ?)", [
        ("hot", "ANNUAL", 45.0, 1.0, 0.05, 0.20, 80.0),
        ("mid", "ANNUAL", 38.0, 1.0, 0.30, 0.00, 40.0),
        ("cool", "ANNUAL", 31.0, 1.0, 0.60, -0.30, 5.0),
        ("hot", "06", 9.0, 1.0, 0.10, 0.20, 80.0),      # LST เมฆหลงเหลือ -> ตัดทิ้งใน serving
        ("mid", "06", 37.0, 0.2, 0.30, 0.00, 40.0),     # valid ต่ำ -> ไม่ใช้ LST
        ("hot", "HOT", 47.0, 1.0, 0.05, 0.20, 80.0),
        ("hot", "2025-03-14", 48.0, 1.0, 0.05, 0.20, 80.0),
    ])
    cur = con.execute(pub.render_grid_sql())
    cols = [d[0] for d in cur.description]
    return [{c: (None if v is None else str(v)) for c, v in zip(cols, r)} for r in cur.fetchall()]


def test_grid_serving_files_and_score():
    cells = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"cell_id": c}, "geometry": square(100.0 + i * 0.001, 13.0, 0.0004)}
        for i, c in enumerate(["hot", "mid", "cool"])]}
    files = pub.build_serving(serving_rows(), None, None, "q1", master={},
                              grid_rows=grid_serving_rows(), grid_fc=cells)
    get = lambda k: json.loads(files["serving/" + k][0])  # noqa: E731
    assert get("meta.json")["grid"] == {"available": True, "cells": 3,
                                        "periods": {"2025": ["ANNUAL", "HOT", "06", "2025-03-14"]}}   # เรียงตามรูปแบบ
    assert len(get("grid/cells.geojson")["features"]) == 3
    annual = get("grid/values_2025_ANNUAL.json")
    i = annual["fields"].index("priority_score")
    assert annual["cells"]["hot"][i] == 100.0 and annual["cells"]["cool"][i] == 0.0
    june = get("grid/values_2025_06.json")
    assert june["cells"]["hot"][0] is None and june["cells"]["mid"][0] is None   # LST ถูกกรองทั้งคู่
    assert june["cells"]["hot"][june["fields"].index("ndbi_mean")] == 0.2         # NDBI ยังอยู่
    assert june["stats"]["lst_mean"] == {"n": 0}


def test_api_grid_routes(monkeypatch):
    cells = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"cell_id": "hot"}, "geometry": square(100.0, 13.0, 0.0004)}]}
    files = pub.build_serving(serving_rows(), None, None, "q1", master={},
                              grid_rows=grid_serving_rows(), grid_fc=cells)
    data = {k[len("serving/"):]: json.loads(v[0]) for k, v in files.items()}
    monkeypatch.setattr(api, "load", lambda key: data.get(key))
    code, body, _ = call("/grid")                                   # ค่าเริ่มต้น = ปีล่าสุด, ANNUAL
    assert code == 200 and body["period"] == "ANNUAL" and "hot" in body["cells"]
    assert call("/grid", {"period": "6"})[1]["period"] == "06"
    assert call("/grid", {"period": "13"})[0] == 400
    assert call("/grid", {"period": "hot"})[1]["period"] == "HOT"
    assert call("/grid", {"period": "2025-03-14"})[1]["period"] == "2025-03-14"
    assert call("/grid", {"period": "../x"})[0] == 400
    assert call("/grid", {"period": "01"})[0] == 404
    assert call("/data/grid.geojson")[0] == 200
    monkeypatch.setattr(api, "load", lambda key: data.get(key) if not key.startswith("grid/") else None)
    assert call("/data/grid.geojson")[0] == 404


def test_grid_cells_in_utm_meters_are_converted_to_lonlat():
    """GEE export กริดเป็น EPSG:32647 (เมตร) -> publish แปลงเป็นองศาให้ (ไม่งั้นกริดไปอยู่นอกโลกบนแผนที่)"""
    # จุดอ้างอิง (ค่าจาก pyproj EPSG:32647 -> 4326): (669516.89, 1535841.54) = (100.5688, 13.8875)
    lon, lat = pub.utm_to_lonlat(669516.89, 1535841.54)
    assert abs(lon - 100.5688) < 1e-6 and abs(lat - 13.8875) < 1e-6
    utm_cell = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"cell_id": "g1"},
        "geometry": {"type": "Polygon", "coordinates": [[[670310, 1535866], [670400, 1535866], [670400, 1535956],
                                                         [670310, 1535956], [670310, 1535866]]]}}]}
    files, _ = pub.build_grid([], utm_cell)
    ring = files["grid/cells.geojson"]["features"][0]["geometry"]["coordinates"][0]
    assert all(100 < x < 101 and 13 < y < 14 for x, y in ring)
    deg = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"cell_id": "g2"},
        "geometry": square(100.5, 13.8, 0.0004)}]}
    ring2 = pub.build_grid([], deg)[0]["grid/cells.geojson"]["features"][0]["geometry"]["coordinates"][0]
    assert ring2[0] == [100.4996, 13.7996]                          # องศาอยู่แล้ว ไม่แปลงซ้ำ


def test_season_rows_average_valid_months_only():
    """รายฤดูของชุมชน = เฉลี่ยรายเดือนในฤดู (เดือนที่เมฆบังไม่นับ) และจัดอันดับแยกเหมือนช่วงเวลาอื่น"""
    rows = serving_rows("INSERT INTO ronnai_curated.community_metrics SELECT community_id, year, radius_m, '07', "
                        "zone_type, lst_mean + 4, lst_p90, 0.1, lst_n_scenes, ndvi_mean, green_ratio, "
                        "ndvi_valid_pixel_ratio, ndvi_n_scenes, builtup_pct, building_count, updated_at "
                        "FROM ronnai_curated.community_metrics WHERE period = '06'")
    rainy = by_key(rows, "RAINY")
    assert rainy["A"]["lst_mean"] == 45.0                     # ก.ค. valid 0.1 -> ไม่นับ เหลือ มิ.ย. = 45
    assert rainy["A"]["lst_scenes"] == 10 and rainy["A"]["priority_rank"] == 1
    assert {r["period"] for r in map(pub.coerce, rows)} == {"ANNUAL", "06", "07", "RAINY"}
