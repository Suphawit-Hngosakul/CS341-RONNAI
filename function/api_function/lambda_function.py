"""Lambda 7: api  API ของหน้าเว็บ dashboard/ (API Gateway HTTP API -> Lambda นี้) อ่านอย่างเดียวจาก s3://<bucket>/serving/

GET /health
GET /meta                                     ปี / ช่วงเวลา / รัศมีที่มี + เวลาที่ publish ล่าสุด
GET /communities?year=&period=&radius=        รายชื่อชุมชนทั้งหมด + ค่า + คะแนน เรียงตามอันดับ (period = ANNUAL | HOT RAINY COOL | 01-12)
GET /communities/{id}?year=&radius=&period=   ชุมชนเดียว: ค่าปัจจุบัน + รายเดือน + เทียบ 3 รัศมี
GET /data/communities.geojson?radius=         ขอบเขตโซนชุมชน
GET /data/buildings.geojson?community=        อาคาร 3D (ทั้งหมด หรือเฉพาะชุมชน)
GET /data/grid.geojson                        รูปทรงกริด 90 ม. (โหลดครั้งเดียว)
GET /grid?year=&period=                       ค่าต่อช่องกริด (LST, NDVI, NDBI, % อาคาร, คะแนน) period = ANNUAL | HOT RAINY COOL | 01-12 | YYYY-MM-DD
"""
import base64
import gzip
import json
import os
import re
import time

BUCKET = os.environ.get("BUCKET", "")
SERVING_PREFIX = os.environ.get("SERVING_PREFIX", "serving/")
CACHE_TTL = int(os.environ.get("CACHE_TTL", "60"))
DEFAULT_RADIUS = int(os.environ.get("DEFAULT_RADIUS", "200"))
GRID_PERIOD_RE = re.compile(r"ANNUAL|HOT|RAINY|COOL|0[1-9]|1[0-2]|\d{4}-\d{2}-\d{2}")
GZIP_MIN_BYTES = 2048          # ตอบแบบ gzip เมื่อ body ใหญ่กว่านี้ (GeoJSON อาคาร ~2 MB -> ~0.4 MB)

_s3 = None
_cache = {}  # key -> {"etag", "obj", "checked"}


def _client():
    global _s3
    if _s3 is None:
        import boto3
        _s3 = boto3.client("s3")
    return _s3


def load(key):
    """อ่าน JSON จาก serving/ พร้อม cache ใน memory (เช็ก ETag ทุก CACHE_TTL วินาที)"""
    full = SERVING_PREFIX + key
    now = time.time()
    c = _cache.get(full)
    if c and now - c["checked"] < CACHE_TTL:
        return c["obj"]
    s3 = _client()
    try:
        if c:
            etag = s3.head_object(Bucket=BUCKET, Key=full)["ETag"]
            if etag == c["etag"]:
                c["checked"] = now
                return c["obj"]
        res = s3.get_object(Bucket=BUCKET, Key=full)
    except Exception as e:  # NoSuchKey / 404
        if "NoSuchKey" in str(e) or "404" in str(e) or "Not Found" in str(e):
            return None
        raise
    obj = json.loads(res["Body"].read())
    _cache[full] = {"etag": res["ETag"], "obj": obj, "checked": now}
    return obj


# ---------------------------------------------------------------------------
def resp(status, body, event=None, ctype="application/json; charset=utf-8", max_age=60):
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": ctype, "Cache-Control": f"public, max-age={max_age}",
               "Access-Control-Allow-Origin": "*"}
    accept = ((event or {}).get("headers") or {}).get("accept-encoding", "")
    if "gzip" in accept and len(raw) > GZIP_MIN_BYTES:
        raw = gzip.compress(raw, 6)
        headers["Content-Encoding"] = "gzip"
        return {"statusCode": status, "headers": headers, "isBase64Encoded": True,
                "body": base64.b64encode(raw).decode("ascii")}
    return {"statusCode": status, "headers": headers, "body": raw.decode("utf-8")}


def err(status, msg, event=None):
    return resp(status, {"error": msg}, event, max_age=0)


def _meta():
    return load("meta.json")


def _pick(q, meta):
    years = meta.get("years") or []
    radii = meta.get("radii") or [DEFAULT_RADIUS]
    try:
        year = int(q.get("year") or (years[-1] if years else 0))
        radius = int(q.get("radius") or (DEFAULT_RADIUS if DEFAULT_RADIUS in radii else radii[0]))
    except ValueError:
        raise ValueError("year / radius ต้องเป็นตัวเลข")
    period = (q.get("period") or "ANNUAL").upper()
    if period != "ANNUAL" and period.isdigit():
        period = period.zfill(2)
    return year, period, radius


def _info():
    data = load("communities.json") or {"items": []}
    return {c["community_id"]: c for c in data["items"]}


def list_communities(q, event):
    meta = _meta()
    year, period, radius = _pick(q, meta)
    rows = [r for r in load("metrics.json")["rows"]
            if r["year"] == year and r["period"] == period and r["radius_m"] == radius]
    info = _info()
    items = [{**info.get(r["community_id"], {"community_id": r["community_id"]}), **r} for r in rows]
    items.sort(key=lambda r: (r.get("priority_rank") is None, r.get("priority_rank") or 0, r["community_id"]))
    tiers = {}
    for r in items:
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    return resp(200, {"year": year, "period": period, "radius_m": radius, "count": len(items),
                      "tiers": tiers, "updated_at": meta.get("updated_at"), "items": items}, event)


def get_community(cid, q, event):
    meta = _meta()
    year, period, radius = _pick(q, meta)
    rows = [r for r in load("metrics.json")["rows"] if r["community_id"] == cid and r["year"] == year]
    if not rows:
        return err(404, f"ไม่พบชุมชน {cid} ในปี {year}", event)
    order = {"HOT": "1", "RAINY": "2", "COOL": "3"}            # เดือน 01-12 -> ฤดู -> ทั้งปี
    series = sorted([r for r in rows if r["radius_m"] == radius],
                    key=lambda r: (r["period"] == "ANNUAL", r["period"] in order, order.get(r["period"], r["period"])))
    current = next((r for r in series if r["period"] == period), None)
    by_radius = sorted([r for r in rows if r["period"] == period], key=lambda r: r["radius_m"])
    return resp(200, {"community": _info().get(cid, {"community_id": cid}), "year": year, "period": period,
                      "radius_m": radius, "current": current, "series": series, "by_radius": by_radius}, event)


def zones_geojson(q, event):
    fc = load("communities.geojson") or {"type": "FeatureCollection", "features": []}
    if q.get("radius"):
        r = int(q["radius"])
        fc = {"type": "FeatureCollection", "features": [f for f in fc["features"] if f["properties"]["radius_m"] == r]}
    return resp(200, fc, event, "application/geo+json; charset=utf-8", max_age=300)


def buildings_geojson(q, event):
    cid = q.get("community")
    key = f"buildings/{cid}.geojson" if cid else "buildings/all.geojson"
    if cid and ("/" in cid or ".." in cid):
        return err(400, "community ไม่ถูกต้อง", event)
    fc = load(key)
    if fc is None:
        if cid:  # ชุมชนนี้ไม่มีอาคารในไฟล์อ้างอิง
            return resp(200, {"type": "FeatureCollection", "features": []}, event, "application/geo+json; charset=utf-8")
        return err(404, "ยังไม่มีข้อมูลอาคาร (อัป data/gee/buildings.geojson แล้วรัน publish)", event)
    return resp(200, fc, event, "application/geo+json; charset=utf-8", max_age=300)


def grid_cells(event):
    fc = load("grid/cells.geojson")
    if fc is None:
        return err(404, "ยังไม่มีกริด 90 ม. (อัป grid_<ปี>.csv เข้า pipeline และ gee/grid_90m.geojson แล้วรัน publish)", event)
    return resp(200, fc, event, "application/geo+json; charset=utf-8", max_age=3600)


def grid_values(q, event):
    meta = _meta()
    gyears = sorted(int(y) for y in ((meta.get("grid") or {}).get("periods") or {}))
    try:
        year = int(q.get("year") or (gyears[-1] if gyears else (meta.get("years") or [0])[-1]))
    except ValueError:
        raise ValueError("year ต้องเป็นตัวเลข")
    period = (q.get("period") or "ANNUAL").upper()
    if period.isdigit() and 1 <= int(period) <= 12:
        period = period.zfill(2)
    elif not GRID_PERIOD_RE.fullmatch(period):
        raise ValueError("period ต้องเป็น ANNUAL, HOT/RAINY/COOL, 01-12 หรือวันที่ YYYY-MM-DD")
    data = load(f"grid/values_{year}_{period}.json")
    if data is None:
        return err(404, f"ไม่มีข้อมูลกริดของ {period} {year}", event)
    return resp(200, data, event, max_age=300)


def lambda_handler(event, context):
    method = (event.get("requestContext", {}).get("http", {}).get("method") or "GET").upper()
    path = (event.get("rawPath") or "/").rstrip("/") or "/"
    q = event.get("queryStringParameters") or {}
    if method == "OPTIONS":
        return {"statusCode": 204, "headers": {"Access-Control-Allow-Origin": "*",
                                               "Access-Control-Allow-Methods": "GET,OPTIONS",
                                               "Access-Control-Allow-Headers": "*"}}
    if method != "GET":
        return err(405, "รองรับเฉพาะ GET", event)
    try:
        if path == "/health":
            return resp(200, {"ok": True, "bucket": BUCKET}, event, max_age=0)
        if _meta() is None:
            return err(503, "ยังไม่มีข้อมูลใน serving/ (รัน pipeline หรือ ./infra/ronnai_aws.sh publish)", event)
        if path == "/meta":
            return resp(200, _meta(), event)
        if path == "/communities":
            return list_communities(q, event)
        if path.startswith("/communities/"):
            return get_community(path.split("/", 2)[2], q, event)
        if path in ("/data/communities.geojson", "/data/communities"):
            return zones_geojson(q, event)
        if path in ("/data/buildings.geojson", "/data/buildings"):
            return buildings_geojson(q, event)
        if path in ("/data/grid.geojson", "/data/grid"):
            return grid_cells(event)
        if path == "/grid":
            return grid_values(q, event)
        return err(404, f"ไม่มี route {path}", event)
    except ValueError as e:
        return err(400, str(e), event)
    except Exception as e:  # noqa: BLE001
        print(f"[api] error {path}: {e!r}")
        return err(500, "internal error", event)
