"""ทดสอบ ingestion/verify_curated.py (Issue #16: ตรวจ curated + เขียน _SUCCESS.json)

รัน:  pip install -r requirements-dev.txt
      python -m pytest tests -q

Athena จำลองด้วย sqlite3 (ไลบรารีมาตรฐาน ไม่ต้องติดตั้งเพิ่ม) S3 จำลองด้วย moto
ใช้ master list ของ contract (gee/communities_voronoi.csv, 77 ชุมชน) × รัศมี 3 × ช่วงเวลา 13 = 3003 แถวที่คาด
SQL ที่สคริปต์ใช้เป็น count / GROUP BY / CASE / DISTINCT ธรรมดา ที่ sqlite รันได้เหมือน Athena
ส่วนที่ไม่ได้ทดสอบที่นี่: การเชื่อมต่อ Athena จริง (class Athena) ต้องลองกับ AWS จริง
"""
import json
import sqlite3
import sys
from pathlib import Path

import boto3
import pytest
import yaml
from moto import mock_aws

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "jobs"))
import verify_curated as vc  # noqa: E402

BUCKET = "cs341-ronnai-test"
KEY = "curated/_SUCCESS.json"
IDS = [f"LS{i:02d}" for i in range(1, 78)]
RADII = (150, 200, 300)
PERIODS = [f"{m:02d}" for m in range(1, 13)] + ["ANNUAL"]
EXPECTED = len(IDS) * len(RADII) * len(PERIODS)            # 3003
TABLE = "community_metrics"
VALUE_COLS = vc.TABLES[TABLE]["complete"]                  # lst_mean, ndvi_mean, builtup_pct
LAST = "community_id = 'LS77' AND radius_m = 300 AND period = 'ANNUAL'"   # แถวเดียว
SOURCES = {"lst": "lst_2026_20261111T1200",
           "ndvi": "ndvi_2026_20261111T1205",
           "buildings": "buildings_2026_20261111T1210"}


class FakeAthena:
    """Athena จำลอง: รัน SQL ด้วย sqlite (ตาราง trusted อยู่ใน schema ronnai_trusted)"""

    def __init__(self, con):
        self.con = con

    def query(self, sql):
        try:
            cur = self.con.execute(sql)
        except sqlite3.OperationalError as e:           # Athena จะ FAILED แบบเดียวกัน
            raise vc.VerifyError(f"Athena query FAILED: {e}")
        cols = [d[0] for d in cur.description]
        return [{c: (None if v is None else str(v)) for c, v in zip(cols, row)} for row in cur.fetchall()]


def build_db(with_batch_id=True):
    con = sqlite3.connect(":memory:")
    cols = ", ".join(f"{c} REAL" for c in VALUE_COLS)
    con.execute(f"CREATE TABLE {TABLE} (community_id TEXT, radius_m INTEGER, period TEXT, year INTEGER, "
                f"zone_type TEXT, {cols})")
    con.executemany(f"INSERT INTO {TABLE} VALUES (?, ?, ?, 2026, 'voronoi', {', '.join('1.0' for _ in VALUE_COLS)})",
                    [(c, r, p) for c in IDS for r in RADII for p in PERIODS])
    con.execute("ATTACH ':memory:' AS ronnai_trusted")
    for src, batch in SOURCES.items():
        extra = ", batch_id TEXT" if with_batch_id else ""
        con.execute(f"CREATE TABLE ronnai_trusted.{src} (community_id TEXT, radius_m INTEGER, year INTEGER{extra})")
        for cid in IDS:
            for b in RADII:
                if with_batch_id:
                    con.execute(f"INSERT INTO ronnai_trusted.{src} VALUES (?, ?, 2026, ?)", [cid, b, batch])
                else:
                    con.execute(f"INSERT INTO ronnai_trusted.{src} VALUES (?, ?, 2026)", [cid, b])
    return con


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    cfg = {"s3": {"bucket": BUCKET, "prefixes": {}},
           "athena": {"workgroup": "ronnai-wg"},
           "glue": {"databases": {"trusted": "ronnai_trusted", "curated": "ronnai_curated"}}}
    cfg_path = tmp_path / "settings.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        yield s3, cfg_path


def run(env, con, *extra):
    _, cfg_path = env
    return vc.main(["--config", str(cfg_path), *extra], athena_factory=lambda: FakeAthena(con))


def success_doc(s3):
    try:
        return json.loads(s3.get_object(Bucket=BUCKET, Key=KEY)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None


# ---------------------------------------------------------------- ผ่าน
def test_expected_rows_comes_from_contract_master_list():
    assert vc.expected_rows(TABLE) == EXPECTED == 3003


def test_pass_writes_success_json_with_source_batches(env, capsys):
    s3, _ = env
    assert run(env, build_db()) == 0
    doc = success_doc(s3)
    assert doc["status"] == "SUCCESS" and doc["table"] == TABLE and doc["year"] == 2026
    assert doc["row_count"] == EXPECTED == doc["expected_rows"]
    assert doc["duplicate_keys"] == 0
    assert doc["coverage_pct"] == 100.0 and doc["complete_rows"] == len(IDS) * len(RADII)   # นับเฉพาะ ANNUAL
    assert doc["batch_id"].startswith("curated_")
    assert doc["source_batches"] == {src: [b] for src, b in SOURCES.items()}
    assert "[PASS]" in capsys.readouterr().out


def test_no_write_passes_without_file(env):
    s3, _ = env
    assert run(env, build_db(), "--no-write") == 0
    assert success_doc(s3) is None


def test_trusted_without_batch_id_column_still_passes_with_warning(env, capsys):
    s3, _ = env
    assert run(env, build_db(with_batch_id=False)) == 0
    assert success_doc(s3)["source_batches"] == {"lst": [], "ndvi": [], "buildings": []}
    assert "batch_id" in capsys.readouterr().err           # เตือนให้สร้างตารางใหม่


def test_trusted_batches_lists_every_distinct_batch():
    con = build_db()
    con.execute("UPDATE ronnai_trusted.lst SET batch_id = 'lst_2026_B' WHERE community_id = 'LS01'")
    found = vc.trusted_batches(FakeAthena(con), "ronnai_trusted", 2026)
    assert found["lst"] == ["lst_2026_20261111T1200", "lst_2026_B"]
    assert found["ndvi"] == [SOURCES["ndvi"]]


# ---------------------------------------------------------------- ไม่ผ่าน
def test_duplicate_key_fails(env, capsys):
    s3, _ = env
    con = build_db()
    con.execute(f"INSERT INTO {TABLE} SELECT * FROM {TABLE} WHERE community_id = 'LS01' AND radius_m = 150 AND period = '01'")
    assert run(env, con) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "key ซ้ำ 1+ ชุด" in out and f"row count = {EXPECTED + 1}" in out
    assert success_doc(s3) is None


def test_duplicate_key_alone_fails_even_when_row_count_matches(env, capsys):
    s3, _ = env
    con = build_db()
    con.execute(f"DELETE FROM {TABLE} WHERE {LAST}")
    con.execute(f"INSERT INTO {TABLE} SELECT * FROM {TABLE} WHERE community_id = 'LS01' AND radius_m = 150 AND period = '01'")
    assert run(env, con) == 1                                # จำนวนแถวพอดี แต่ key ซ้ำ
    out = capsys.readouterr().out
    assert "key ซ้ำ 1+ ชุด" in out and "row count =" not in out
    assert success_doc(s3) is None


def test_missing_row_fails(env):
    s3, _ = env
    con = build_db()
    con.execute(f"DELETE FROM {TABLE} WHERE {LAST}")
    assert run(env, con) == 1
    assert success_doc(s3) is None


def test_null_value_fails_coverage_but_passes_with_lower_threshold(env):
    s3, _ = env
    con = build_db()
    con.execute(f"UPDATE {TABLE} SET lst_mean = NULL WHERE community_id = 'LS05' AND radius_m = 200 AND period = 'ANNUAL'")
    assert run(env, con) == 1                               # 230/231 = 99.57% < 100
    assert success_doc(s3) is None
    assert run(env, con, "--min-coverage", "99") == 0
    assert success_doc(s3)["coverage_pct"] == 99.57


def test_null_monthly_values_do_not_fail_coverage(env):
    """เดือนที่เมฆบัง (lst/ndvi ว่าง) ไม่ทำให้ verify ล้ม: coverage นับเฉพาะแถว ANNUAL"""
    s3, _ = env
    con = build_db()
    con.execute(f"UPDATE {TABLE} SET lst_mean = NULL, ndvi_mean = NULL WHERE period IN ('06', '07', '08')")
    assert run(env, con) == 0
    doc = success_doc(s3)
    assert doc["coverage_pct"] == 100.0 and doc["other_coverage_pct"] == 75.0     # 9 จาก 12 เดือนครบ


def test_expected_rows_option_overrides_csv(env):
    assert run(env, build_db(), "--expected-rows", str(EXPECTED - 1), "--no-write") == 1


def test_failed_run_keeps_old_success_json_and_warns(env, capsys):
    s3, _ = env
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=b'{"old": true}')
    con = build_db()
    con.execute(f"DELETE FROM {TABLE} WHERE {LAST}")
    assert run(env, con) == 1
    assert "รอบก่อนยังอยู่" in capsys.readouterr().out
    assert success_doc(s3) == {"old": True}                  # ไม่ลบ ไม่เขียนทับ


# ---------------------------------------------------------------- error
def test_missing_config_is_error_exit_2(tmp_path, capsys):
    code = vc.main(["--config", str(tmp_path / "nope.yaml")], athena_factory=lambda: None)
    assert code == 2
    assert "ไม่พบ" in capsys.readouterr().err


# ---------------------------------------------------------------- zone_type (#33)
@pytest.mark.parametrize("zone, problem", [(None, "zone_type ว่าง"), ("point", "zone_type ปนกัน")])
def test_mixed_or_missing_zone_type_fails(zone, problem):
    con = build_db()
    con.execute(f"UPDATE {TABLE} SET zone_type = ? WHERE community_id = 'LS01'", [zone])
    result, problems = vc.run_checks(FakeAthena(con), TABLE, 2026, EXPECTED, 100.0)
    assert any(problem in p for p in problems)


def test_single_zone_type_is_reported():
    result, problems = vc.run_checks(FakeAthena(build_db()), TABLE, 2026, EXPECTED, 100.0)
    assert problems == [] and result["zone_types"] == ["voronoi"]
