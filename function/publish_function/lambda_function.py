"""Lambda 6: publish_batch  curated -> serving/ (ชั้นที่ API ของหน้าเว็บอ่าน)

ทำงานเป็นขั้น PublishServing ของ state machine (หลัง VerifyCurated ผ่าน) และเรียกเองได้จาก
./infra/ronnai_aws.sh publish (เช่นหลังอัปไฟล์อ้างอิงใหม่)

  1. Athena: sql/serving/community_priority.sql บน ronnai_curated.community_metrics
     -> คะแนนความเร่งด่วนต่อ ชุมชน × รัศมี × ช่วงเวลา × ปี (ทุกปีที่มีใน curated)
  2. ชื่อ/เขต/พิกัดชุมชนจาก master list ของ contract (gee/communities_voronoi.csv)
  3. raw/reference/communities.geojson (โซน Voronoi จาก GEE ถ้ามี) -> ขอบเขต + จุดศูนย์กลาง
  4. raw/reference/buildings.geojson (อาคาร 3D ไว้แสดงผลเท่านั้น ไม่ใช้คำนวณคะแนน)
     -> ปัดพิกัด, ผูกเข้าชุมชน (point-in-polygon ถ้ามีโซน), แยกไฟล์ต่อชุมชน
  5. กริด 90 ม. (ถ้ามี): Athena sql/serving/grid_cells.sql บน ronnai_trusted.grid + raw/reference/grid_90m.geojson
     -> serving/grid/cells.geojson (รูปทรง) + serving/grid/values_<ปี>_<ช่วงเวลา>.json (ค่าต่อช่อง)
     (ไฟล์ source = "grid" มาที่ขั้นนี้ตรงจาก ValidateBatch ไม่ผ่าน Transform/Verify เพราะไม่ผูกกับชุมชน)
  6. เขียน serving/metrics.json, communities.json, communities.geojson, buildings/*.geojson แล้ว meta.json ท้ายสุด

input  : output ของ verify (ใช้แค่ bucket ถ้ามี)  หรือ {} เมื่อเรียกเอง
output : {"status": "PUBLISHED", "metric_rows", "communities", "zones", "buildings", ...}
error  : Athena FAILED / หมดเวลา -> raise (state machine จบที่ PublishFailed ข้อมูล curated ยังถูกต้อง)

ตัวแปรสภาพแวดล้อม: BUCKET, ATHENA_WORKGROUP (ronnai-wg), CURATED_DB (ronnai_curated),
                    REF_PREFIX (raw/reference/), SERVING_PREFIX (serving/), ATHENA_TIMEOUT_SEC (240)
"""
import csv
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE if (HERE / "sql").is_dir() else HERE.parents[1]
SQL_FILE = ROOT / "sql" / "serving" / "community_priority.sql"
GRID_SQL_FILE = ROOT / "sql" / "serving" / "grid_cells.sql"
GRID_FIELDS = ["lst_mean", "ndvi_mean", "ndbi_mean", "builtup_pct", "priority_score"]

BUCKET = os.environ.get("BUCKET", "")
WORKGROUP = os.environ.get("ATHENA_WORKGROUP", "ronnai-wg")
CURATED_DB = os.environ.get("CURATED_DB", "ronnai_curated")
TRUSTED_DB = os.environ.get("TRUSTED_DB", "ronnai_trusted")
REF_PREFIX = os.environ.get("REF_PREFIX", "raw/reference/")
SERVING_PREFIX = os.environ.get("SERVING_PREFIX", "serving/")
ATHENA_TIMEOUT = int(os.environ.get("ATHENA_TIMEOUT_SEC", "240"))

INT_COLS = {"radius_m", "year", "building_count", "lst_scenes", "ndvi_scenes", "priority_rank", "n_ranked"}
STR_COLS = {"community_id", "period", "tier"}
NAME_KEYS = ("community_name", "name_th", "name", "comm_name", "ชื่อชุมชน")
DISTRICT_KEYS = ("district", "district_th", "khet", "เขต")


# ---------------------------------------------------------------------------
# 1) Athena
def render_sql():
    sql = SQL_FILE.read_text(encoding="utf-8")
    return sql.replace("ronnai_curated.", f"{CURATED_DB}.").strip().rstrip(";")


def render_grid_sql():
    sql = GRID_SQL_FILE.read_text(encoding="utf-8")
    return sql.replace("ronnai_trusted.", f"{TRUSTED_DB}.").strip().rstrip(";")


def load_master_list(root=ROOT):
    """ชื่อ/เขต/พิกัดชุมชนจาก master list ของ contracts/lst.yaml (ไม่มีไฟล์ -> {})"""
    path, col = root / "gee" / "communities_voronoi.csv", "community_id"
    try:
        import yaml
        ml = (yaml.safe_load((root / "contracts" / "lst.yaml").read_text(encoding="utf-8")) or {}).get("master_list")
        if ml:
            path, col = root / ml["path"], ml["column"]
    except Exception as e:  # noqa: BLE001  ไม่มี pyyaml/contract -> ใช้ค่าเริ่มต้น
        print(f"[publish] อ่าน contract ไม่ได้ ({e}) ใช้ {path}")
    if not path.exists():
        return {}
    out = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            cid = (r.get(col) or "").strip()
            if not cid:
                continue
            d = {"community_id": cid, "name": (r.get("name") or "").strip() or None,
                 "district": (r.get("district") or "").strip() or None}
            try:
                d["lat"], d["lon"] = round(float(r["lat"]), 6), round(float(r["lon"]), 6)
            except (KeyError, TypeError, ValueError):
                pass
            out[cid] = d
    return out


def run_athena(athena, sql, timeout_s=ATHENA_TIMEOUT):
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=WORKGROUP)["QueryExecutionId"]
    t0 = time.time()
    while True:
        st = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        if time.time() - t0 > timeout_s:
            athena.stop_query_execution(QueryExecutionId=qid)
            raise TimeoutError(f"Athena query {qid} เกิน {timeout_s}s")
        time.sleep(1.5)
    if st["State"] != "SUCCEEDED":
        raise RuntimeError(f"Athena {st['State']}: {st.get('StateChangeReason')}")

    rows, header, token = [], None, None
    while True:
        kw = {"QueryExecutionId": qid, "MaxResults": 1000}
        if token:
            kw["NextToken"] = token
        res = athena.get_query_results(**kw)
        for r in res["ResultSet"]["Rows"]:
            vals = [c.get("VarCharValue") for c in r["Data"]]
            if header is None:
                header = vals
                continue
            rows.append(dict(zip(header, vals)))
        token = res.get("NextToken")
        if not token:
            break
    return qid, rows


def coerce(row):
    out = {}
    for k, v in row.items():
        if v is None or v == "":
            out[k] = None
        elif k in STR_COLS:
            out[k] = v
        elif k in INT_COLS:
            out[k] = int(float(v))
        else:
            out[k] = float(v)
    return out


# ---------------------------------------------------------------------------
# 2-3) เรขาคณิต (ไม่ใช้ shapely เพื่อให้ zip เล็ก)
def _rings(geom):
    t, c = geom["type"], geom["coordinates"]
    if t == "Polygon":
        return [c]
    if t == "MultiPolygon":
        return list(c)
    return []


def _bbox(geom):
    xs, ys = [], []
    for poly in _rings(geom):
        for x, y, *_ in poly[0]:
            xs.append(x)
            ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _in_ring(x, y, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def point_in_geom(x, y, geom):
    for poly in _rings(geom):
        if _in_ring(x, y, poly[0]) and not any(_in_ring(x, y, h) for h in poly[1:]):
            return True
    return False


def centroid(geom):
    """centroid เชิงพื้นที่ของ polygon วงนอก (พอสำหรับวางหมุด/ซูมกล้อง)"""
    best, best_a = None, 0.0
    for poly in _rings(geom):
        ring = poly[0]
        a = cx = cy = 0.0
        for i in range(len(ring) - 1):
            x0, y0 = ring[i][0], ring[i][1]
            x1, y1 = ring[i + 1][0], ring[i + 1][1]
            cr = x0 * y1 - x1 * y0
            a += cr
            cx += (x0 + x1) * cr
            cy += (y0 + y1) * cr
        if a and abs(a) > best_a:
            best_a, best = abs(a), (cx / (3 * a), cy / (3 * a))
    if best is None:
        b = _bbox(geom)
        best = ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) if b else (None, None)
    return best


def _round_coords(c, nd=6):
    if isinstance(c, (int, float)):
        return round(c, nd)
    return [_round_coords(v, nd) for v in c]


def _first(props, keys):
    for k in keys:
        v = props.get(k)
        if v not in (None, ""):
            return v
    return None


def prepare_communities(fc):
    """โซน Voronoi (community_id × radius_m) -> features ที่สะอาด + ข้อมูลต่อชุมชน"""
    zones, info = [], {}
    for f in (fc or {}).get("features", []):
        p = {k.lstrip("﻿"): v for k, v in (f.get("properties") or {}).items()}
        cid = p.get("community_id")
        if not cid or not f.get("geometry"):
            continue
        r = int(float(p.get("radius_m") or 0))
        geom = {"type": f["geometry"]["type"], "coordinates": _round_coords(f["geometry"]["coordinates"])}
        zones.append({"type": "Feature", "geometry": geom,
                      "properties": {"community_id": cid, "radius_m": r}, "_bbox": _bbox(geom)})
        d = info.setdefault(cid, {"community_id": cid, "name": None, "district": None, "_r": -1})
        d["name"] = d["name"] or _first(p, NAME_KEYS)
        d["district"] = d["district"] or _first(p, DISTRICT_KEYS)
        if r > d["_r"]:  # ใช้โซนรัศมีใหญ่สุดหา centroid
            d["_r"] = r
            d["lon"], d["lat"] = [round(v, 6) for v in centroid(geom)]
            d["bbox"] = [round(v, 6) for v in _bbox(geom)]
    for d in info.values():
        d.pop("_r", None)
    return zones, info


def assign_buildings(bfc, zones):
    """ปัดพิกัด + ใส่ community_id และ zone_radius_m (รัศมีเล็กสุดที่อาคารตกอยู่)"""
    by_radius = {}
    for z in zones:
        by_radius.setdefault(z["properties"]["radius_m"], []).append(z)
    radii = sorted(by_radius)
    out = []
    for f in (bfc or {}).get("features", []):
        g = f.get("geometry")
        if not g or g["type"] not in ("Polygon", "MultiPolygon"):
            continue
        geom = {"type": g["type"], "coordinates": _round_coords(g["coordinates"])}
        p = dict(f.get("properties") or {})
        floors = p.get("floors")
        height = p.get("height_m")
        if height in (None, "") and floors not in (None, ""):
            height = float(floors) * 3.2
        p["height_m"] = round(float(height), 2) if height not in (None, "") else 3.2
        p["floors"] = int(round(float(floors))) if floors not in (None, "") else max(1, round(p["height_m"] / 3.2))
        x, y = centroid(geom)
        p["community_id"], p["zone_radius_m"] = None, None
        for r in radii:  # เล็ก -> ใหญ่
            for z in by_radius[r]:
                b = z["_bbox"]
                if b and b[0] <= x <= b[2] and b[1] <= y <= b[3] and point_in_geom(x, y, z["geometry"]):
                    p["community_id"], p["zone_radius_m"] = z["properties"]["community_id"], r
                    break
            if p["community_id"]:
                break
        out.append({"type": "Feature", "geometry": geom, "properties": p})
    return out


def building_stats(buildings):
    st = {}
    for f in buildings:
        p = f["properties"]
        cid = p.get("community_id")
        if not cid:
            continue
        s = st.setdefault(cid, {"n": 0, "floors": 0.0, "hmax": 0.0, "area": 0.0, "tall": 0})
        s["n"] += 1
        s["floors"] += p["floors"]
        s["hmax"] = max(s["hmax"], p["height_m"])
        s["area"] += float(p.get("area_sqm") or 0)
        s["tall"] += 1 if p["floors"] >= 6 else 0
    return {cid: {"ref_buildings": s["n"], "avg_floors": round(s["floors"] / s["n"], 2),
                  "max_height_m": round(s["hmax"], 1), "footprint_sqm": round(s["area"], 1),
                  "tall_buildings": s["tall"]} for cid, s in st.items()}


# ---------------------------------------------------------------------------
SEASONS = ("HOT", "RAINY", "COOL")


def period_sort_key(p):
    """ANNUAL -> ฤดู (ร้อน ฝน หนาว) -> เดือน 01-12 -> รายฉาก (วันที่)"""
    if p == "ANNUAL":
        return (0, p)
    if p in SEASONS:
        return (1, str(SEASONS.index(p)))
    return (2, p) if len(p) == 2 else (3, p)


def _quantile(sorted_vals, q):
    return sorted_vals[min(len(sorted_vals) - 1, max(0, int(round(q * (len(sorted_vals) - 1)))))]


def utm_to_lonlat(x, y, zone=47, north=True):
    """UTM (WGS84) -> (lon, lat) สูตรมาตรฐาน (Snyder) แม่นระดับเซนติเมตร ไม่ต้องใช้ pyproj"""
    import math
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    x -= 500000.0
    if not north:
        y -= 10000000.0
    m = y / k0
    mu = m / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
          + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
          + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    s1, c1, t1 = math.sin(p1), math.cos(p1), math.tan(p1)
    n1 = a / math.sqrt(1 - e2 * s1 ** 2)
    tt, cc = t1 ** 2, ep2 * c1 ** 2
    r1 = a * (1 - e2) / (1 - e2 * s1 ** 2) ** 1.5
    d = x / (n1 * k0)
    lat = p1 - (n1 * t1 / r1) * (d ** 2 / 2 - (5 + 3 * tt + 10 * cc - 4 * cc ** 2 - 9 * ep2) * d ** 4 / 24
                                 + (61 + 90 * tt + 298 * cc + 45 * tt ** 2 - 252 * ep2 - 3 * cc ** 2) * d ** 6 / 720)
    lon = (d - (1 + 2 * tt + cc) * d ** 3 / 6
           + (5 - 2 * cc + 28 * tt - 3 * cc ** 2 + 8 * ep2 + 24 * tt ** 2) * d ** 5 / 120) / c1
    return math.degrees(lon) + (zone - 1) * 6 - 180 + 3, math.degrees(lat)


def _to_lonlat(c):
    """พิกัดที่เป็นเมตร (UTM 47N / EPSG:32647 เช่น [672345, 1534567]) -> องศา ส่วนพิกัดองศาอยู่แล้วคงเดิม"""
    if isinstance(c[0], (int, float)):
        return list(utm_to_lonlat(c[0], c[1])) if abs(c[0]) > 180 or abs(c[1]) > 90 else c
    return [_to_lonlat(v) for v in c]


def build_grid(grid_rows, grid_fc):
    """กริด 90 ม.: รูปทรง (ครั้งเดียว) + ค่าต่อช่องแยกไฟล์ตาม (ปี, ช่วงเวลา) เก็บเป็น array สั้น ๆ ให้เว็บโหลดเร็ว"""
    files, summary = {}, {"available": False, "cells": 0, "periods": {}}
    cells = []
    for f in (grid_fc or {}).get("features", []):
        p = {k.lstrip("\ufeff"): v for k, v in (f.get("properties") or {}).items()}
        if p.get("cell_id") and f.get("geometry"):
            cells.append({"type": "Feature", "properties": {"cell_id": p["cell_id"]},
                          "geometry": {"type": f["geometry"]["type"],
                                       # GEE อาจ export กริดเป็นพิกัด EPSG:32647 (เมตร) แผนที่ต้องใช้องศา
                                       "coordinates": _round_coords(_to_lonlat(f["geometry"]["coordinates"]))}})
    if cells:
        files["grid/cells.geojson"] = {"type": "FeatureCollection", "features": cells}
        summary["cells"] = len(cells)
    groups = {}
    for r in grid_rows or []:
        groups.setdefault((int(float(r["year"])), r["period"]), []).append(r)
    for (year, period), rows in sorted(groups.items()):
        vals, stats = {}, {}
        for r in rows:
            vals[r["cell_id"]] = [None if r.get(k) in (None, "") else float(r[k]) for k in GRID_FIELDS]
        for i, k in enumerate(GRID_FIELDS):
            xs = sorted(v[i] for v in vals.values() if v[i] is not None)
            stats[k] = {"n": len(xs), "p02": _quantile(xs, 0.02), "p98": _quantile(xs, 0.98)} if xs else {"n": 0}
        files[f"grid/values_{year}_{period}.json"] = {"year": year, "period": period, "fields": GRID_FIELDS,
                                                      "stats": stats, "cells": vals}
        summary["periods"].setdefault(str(year), []).append(period)
    for y in summary["periods"]:
        summary["periods"][y].sort(key=period_sort_key)
    summary["available"] = bool(cells) and bool(groups)
    return files, summary


def build_serving(rows, communities_fc=None, buildings_fc=None, query_id=None, master=None,
                  grid_rows=None, grid_fc=None):
    """คืน dict ของ {key ใน S3: (bytes, content_type)}  — แยกไว้ให้ทดสอบได้โดยไม่ต้องมี AWS"""
    rows = [coerce(r) for r in rows]
    zones, info = prepare_communities(communities_fc)
    buildings = assign_buildings(buildings_fc, zones) if buildings_fc else []
    bstats = building_stats(buildings)

    master = master if master is not None else {}
    ids = sorted({r["community_id"] for r in rows} | set(info) | set(master))
    communities = []
    for cid in ids:
        d = {k: v for k, v in master.get(cid, {"community_id": cid}).items() if v is not None}
        for k, v in info.get(cid, {}).items():       # โซนจาก GEE แม่นกว่าพิกัดใน master list
            if v is not None:
                d[k] = v
        d.update(bstats.get(cid, {}))
        communities.append(d)

    out = {}

    def put(key, obj, ctype="application/json"):
        out[SERVING_PREFIX + key] = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), ctype)

    put("metrics.json", {"rows": rows})
    put("communities.json", {"items": communities})
    put("communities.geojson", {"type": "FeatureCollection",
                                "features": [{k: v for k, v in z.items() if k != "_bbox"} for z in zones]},
        "application/geo+json")
    put("buildings/all.geojson", {"type": "FeatureCollection", "features": buildings}, "application/geo+json")
    groups = {}
    for b in buildings:
        groups.setdefault(b["properties"]["community_id"] or "_none", []).append(b)
    for cid, feats in groups.items():
        put(f"buildings/{cid}.geojson", {"type": "FeatureCollection", "features": feats}, "application/geo+json")

    gfiles, gsummary = build_grid(grid_rows, grid_fc)
    for k, obj in gfiles.items():
        put(k, obj, "application/geo+json" if k.endswith(".geojson") else "application/json")

    years = sorted({r["year"] for r in rows})
    put("meta.json", {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "athena_query_id": query_id,
        "years": years,
        "periods": sorted({r["period"] for r in rows}, key=lambda p: (p == "ANNUAL", p)),
        "radii": sorted({r["radius_m"] for r in rows}),
        "counts": {"metric_rows": len(rows), "communities": len(ids), "zones": len(zones),
                   "buildings": len(buildings),
                   "buildings_unassigned": len(groups.get("_none", []))},
        "has_geometry": bool(zones),
        "grid": gsummary,
        "source": f"{CURATED_DB}.community_metrics",
        "score": {"method": "equal-weight percentile rank within (year, period, radius)",
                  "weights": {"lst": 1, "green": 1, "density": 1},
                  "tiers": {"high": ">= 66.67", "moderate": "33.33 - 66.67", "low": "< 33.33"}},
    })
    return out


def _load_json(s3, bucket, key):
    try:
        return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        print(f"[publish] ไม่พบ s3://{bucket}/{key} (ข้าม)")
        return None


def load_grid(s3, athena, bucket):
    """กริด 90 ม. (ไม่บังคับ): ยังไม่มีตาราง/ข้อมูล -> ([], None) โดยไม่ทำให้ publish ล้ม"""
    try:
        run_athena(athena, f"MSCK REPAIR TABLE {TRUSTED_DB}.grid")      # ลงทะเบียน partition ปีใหม่ (ไม่ผ่าน transform)
        gq, grid_rows = run_athena(athena, render_grid_sql())
    except Exception as e:  # noqa: BLE001  ตาราง grid ยังไม่ถูกสร้าง (deploy เวอร์ชันเก่า) ฯลฯ
        print(f"[publish] ข้ามกริด 90 ม.: {e}")
        return [], None
    print(f"[publish] Athena {gq}: กริด {len(grid_rows)} แถว")
    return grid_rows, (_load_json(s3, bucket, REF_PREFIX + "grid_90m.geojson") if grid_rows else None)


def lambda_handler(event, context=None):
    import boto3  # import ตรงนี้เพื่อให้ทดสอบ build_serving ได้โดยไม่มี boto3

    event = event or {}
    bucket = event.get("bucket") or BUCKET
    s3, athena = boto3.client("s3"), boto3.client("athena")
    qid, rows = run_athena(athena, render_sql())
    print(f"[publish] Athena {qid}: {len(rows)} แถว")
    comm = _load_json(s3, bucket, REF_PREFIX + "communities.geojson")
    bld = _load_json(s3, bucket, REF_PREFIX + "buildings.geojson")
    grid_rows, grid_fc = load_grid(s3, athena, bucket)

    files = build_serving(rows, comm, bld, qid, master=load_master_list(), grid_rows=grid_rows, grid_fc=grid_fc)
    old = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=SERVING_PREFIX + "buildings/"):
        old += [o["Key"] for o in page.get("Contents", [])]
    stale = [{"Key": k} for k in old if k not in files]
    meta_key = SERVING_PREFIX + "meta.json"
    for key, (body, ctype) in files.items():
        if key != meta_key:
            s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType=ctype)
    for i in range(0, len(stale), 1000):                     # ไฟล์อาคารรายชุมชนชุดเก่าที่ไม่มีแล้ว
        s3.delete_objects(Bucket=bucket, Delete={"Objects": stale[i:i + 1000]})
    body, ctype = files[meta_key]                            # meta เขียนท้ายสุด = serving ชุดนี้ครบแล้ว
    s3.put_object(Bucket=bucket, Key=meta_key, Body=body, ContentType=ctype)

    meta = json.loads(body)
    print(f"[publish] เขียน {len(files)} ไฟล์ -> s3://{bucket}/{SERVING_PREFIX} {meta['counts']}")
    return {"bucket": bucket, "status": "PUBLISHED", "files": len(files), "updated_at": meta["updated_at"],
            **meta["counts"]}
