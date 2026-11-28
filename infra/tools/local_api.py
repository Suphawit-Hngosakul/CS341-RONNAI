"""รัน pipeline + API ทั้งสายบนเครื่อง (ไม่ต้องเปิด Learner Lab) ไว้พัฒนา/ทดสอบหน้าเว็บ dashboard/

  pip install -r requirements-dev.txt          # ต้องมี duckdb
  python infra/tools/local_api.py              # ใช้ data/gee_2025/*.csv -> http://localhost:8787
  YEAR=2025 PORT=8787 python infra/tools/local_api.py

ทำเหมือนบน AWS ทุกขั้น แค่เปลี่ยนที่เก็บ/เครื่องคำนวณ:
  validate  : jobs/validate_gate.py (contracts จริง) -> .local_lake/trusted/ + quarantine/
  transform : sql/curated_merge.sql บล็อก [2] MERGE บน DuckDB (แทน Athena/Iceberg)
  publish   : sql/serving/community_priority.sql + function/publish_function (build_serving)
  api       : function/api_function ตอบผ่าน HTTP (route เดียวกับ API Gateway)
ไฟล์อ้างอิง (ไม่บังคับ): gee/communities_voronoi.geojson หรือ data/gee/communities.geojson, data/gee/buildings.geojson
กริด 90 ม. (ไม่บังคับ): data/gee_<ปี>/grid_<ปี>.csv + gee/grid_90m.geojson (จาก gee/ronnai_grid_90m.js)
"""
import importlib.util
import json
import os
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

REPO = Path(__file__).resolve().parents[2]
YEAR = int(os.environ.get("YEAR", "2025"))
PORT = int(os.environ.get("PORT", "8787"))
DATA_DIR = Path(os.environ.get("DATA_DIR", REPO / "data" / f"gee_{YEAR}"))
REF_DIRS = [REPO / "gee", REPO / "data" / "gee"]
SOURCES = ("lst", "ndvi", "buildings")


def _mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _ref(*names):
    for d in REF_DIRS:
        for n in names:
            p = d / n
            if p.exists():
                print(f"[local] ใช้ {p.relative_to(REPO)}")
                return json.loads(p.read_text(encoding="utf-8"))
    print(f"[local] ไม่พบ {names[0]} (ข้าม)")
    return None


def build_store():
    import duckdb

    sys.path.insert(0, str(REPO / "jobs"))
    import validate_gate as gate

    lake = Path(tempfile.mkdtemp(prefix="ronnai_lake_"))
    store = gate.LocalStore(lake)
    has_grid = (DATA_DIR / f"grid_{YEAR}.csv").exists()
    for s in SOURCES + (("grid",) if has_grid else ()):
        f = DATA_DIR / f"{s}_{YEAR}.csv"
        if not f.exists():
            sys.exit(f"ไม่พบ {f}")
        rep = gate.gate_batch(store, {}, source=s, year=YEAR, batch_id=f"{s}_{YEAR}_local",
                              data=f.read_bytes(), file_name=f.name, log_dir=lake / "logs")
        print(f"[local] validate {s}: {rep['status']} ผ่าน {rep['passed']} กัก {rep['quarantined']}")

    tf = _mod("tf", REPO / "function" / "transform_function" / "lambda_function.py")
    blocks = tf.sql_blocks((REPO / "sql" / "curated_merge.sql").read_text(encoding="utf-8"))
    con = duckdb.connect()
    con.execute("CREATE SCHEMA ronnai_trusted; CREATE SCHEMA ronnai_curated")
    for s in SOURCES + (("grid",) if has_grid else ()):
        p = (lake / "trusted" / s / f"year={YEAR}" / f"{s}.parquet").as_posix()
        con.execute(f"CREATE TABLE ronnai_trusted.{s} AS SELECT *, {YEAR} AS year FROM read_parquet('{p}')")
    con.execute(blocks[1].split("PARTITIONED BY")[0].replace("CREATE TABLE IF NOT EXISTS", "CREATE TABLE"))
    con.execute(blocks[2].replace("year = 2026", f"year = {YEAR}"))
    print(f"[local] curated: {con.execute('SELECT count(*) FROM ronnai_curated.community_metrics').fetchone()[0]} แถว")

    pub = _mod("publish", REPO / "function" / "publish_function" / "lambda_function.py")
    cur = con.execute(pub.render_sql())
    cols = [d[0] for d in cur.description]
    rows = [{c: (None if v is None else str(v)) for c, v in zip(cols, r)} for r in cur.fetchall()]
    grid_rows, grid_fc = [], None
    if has_grid:
        cur = con.execute(pub.render_grid_sql())
        gcols = [d[0] for d in cur.description]
        grid_rows = [{c: (None if v is None else str(v)) for c, v in zip(gcols, r)} for r in cur.fetchall()]
        grid_fc = _ref("grid_90m.geojson")
        print(f"[local] กริด 90 ม.: {len(grid_rows)} แถว")
    files = pub.build_serving(rows, _ref("communities_voronoi.geojson", "communities.geojson"),
                              _ref("buildings.geojson"), "local-duckdb", master=pub.load_master_list(REPO),
                              grid_rows=grid_rows, grid_fc=grid_fc)
    store = {k[len(pub.SERVING_PREFIX):]: json.loads(v[0]) for k, v in files.items()}
    print(f"[local] serving: {store['meta.json']['counts']}")
    return store


def main():
    store = build_store()
    api = _mod("api", REPO / "function" / "api_function" / "lambda_function.py")
    api.load = lambda key: store.get(key)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, method):
            u = urlsplit(self.path)
            ev = {"rawPath": u.path, "queryStringParameters": dict(parse_qsl(u.query)) or None,
                  "requestContext": {"http": {"method": method}}, "headers": {}}
            r = api.lambda_handler(ev, None)
            body = (r.get("body") or "").encode("utf-8")
            self.send_response(r["statusCode"])
            for k, v in (r.get("headers") or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send("GET")

        def do_OPTIONS(self):
            self._send("OPTIONS")

        def log_message(self, fmt, *args):
            sys.stderr.write("[local] " + fmt % args + "\n")

    print(f"[local] API พร้อมที่ http://localhost:{PORT}  (dashboard/public/config.json ชี้มาที่นี่)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
