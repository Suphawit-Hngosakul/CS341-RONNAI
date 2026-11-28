-- =====================================================================
-- glue_trusted.sql  (Issue #14)
-- ลงทะเบียนตาราง trusted (Parquet) ใน Glue Data Catalog ผ่าน Athena
-- Register trusted Parquet tables in the Glue Data Catalog via Athena.
--
-- วิธีรัน / How to run:
--   Athena console, region us-east-1, workgroup ronnai-wg
--   รันทีละ 1 statement ตามบล็อก [1] -> [2] -> [3] -> [4]
--   Run one statement at a time, block by block [1]..[4].
--
-- หมายเหตุ / Notes:
--   - คอลัมน์ตรงกับ Parquet ที่ validate_gate.py เขียน (int64 = bigint)
--     Columns match the Parquet written by the gate (int64 = bigint).
--   - year เป็น partition จาก path trusted/SOURCE/year=YYYY/
--     year is the partition taken from path trusted/SOURCE/year=YYYY/.
--   - v3 (Voronoi): radius_m 150/200/300 + period ('01'..'12', 'ANNUAL') แทน buffer_m 300/500 ของ v2
--     ตาราง v2 เดิม (มี buffer_m) ต้อง DROP ก่อน — ./infra/ronnai_aws.sh deploy ทำให้เอง (ข้อมูลใน S3 ไม่ถูกลบ)
--   - AWS account อื่น: แก้ bucket cs341-ronnai-ACCOUNTID ใน LOCATION
--     For another AWS account change bucket cs341-ronnai-ACCOUNTID in LOCATION.
-- =====================================================================


-- ---------------------------------------------------------------------
-- [1] สร้างตาราง / create tables (รันครั้งเดียว รันซ้ำได้ / run once, safe to rerun)
-- ---------------------------------------------------------------------

-- [1a] LST: อุณหภูมิพื้นผิว / land surface temperature
CREATE EXTERNAL TABLE IF NOT EXISTS ronnai_trusted.lst (
    community_id      string,
    radius_m          bigint,
    period            string,
    zone_type         string,
    lst_mean          double,
    lst_p90           double,
    valid_pixel_ratio double,
    n_scenes          bigint,
    batch_id          string
)
PARTITIONED BY (year int)
STORED AS PARQUET
LOCATION 's3://cs341-ronnai-477710504722/trusted/lst/';

-- [1b] NDVI: พื้นที่สีเขียว / vegetation
CREATE EXTERNAL TABLE IF NOT EXISTS ronnai_trusted.ndvi (
    community_id      string,
    radius_m          bigint,
    period            string,
    zone_type         string,
    ndvi_mean         double,
    green_ratio       double,
    valid_pixel_ratio double,
    n_scenes          bigint,
    batch_id          string
)
PARTITIONED BY (year int)
STORED AS PARQUET
LOCATION 's3://cs341-ronnai-477710504722/trusted/ndvi/';

-- [1c] Buildings: สิ่งปลูกสร้าง / built-up
CREATE EXTERNAL TABLE IF NOT EXISTS ronnai_trusted.buildings (
    community_id      string,
    radius_m          bigint,
    period            string,
    zone_type         string,
    builtup_pct       double,
    building_count    bigint,
    batch_id          string
)
PARTITIONED BY (year int)
STORED AS PARQUET
LOCATION 's3://cs341-ronnai-477710504722/trusted/buildings/';

-- [1d] Grid: กริด 90 ม. (LST/NDVI/NDBI/% อาคาร ต่อช่อง × ช่วงเวลา: annual/season/month/scene) / 90 m grid cells
CREATE EXTERNAL TABLE IF NOT EXISTS ronnai_trusted.grid (
    cell_id           string,
    period_type       string,
    period            string,
    grid_size_m       bigint,
    lst_mean          double,
    lst_valid_ratio   double,
    lst_scenes        bigint,
    ndvi_mean         double,
    ndbi_mean         double,
    s2_valid_ratio    double,
    s2_scenes         bigint,
    builtup_pct       double,
    batch_id          string
)
PARTITIONED BY (year int)
STORED AS PARQUET
LOCATION 's3://cs341-ronnai-477710504722/trusted/grid/';


-- ---------------------------------------------------------------------
-- [2] โหลด partition / load partitions (รันซ้ำเมื่อมีปีใหม่ / rerun when a new year appears)
-- ---------------------------------------------------------------------
MSCK REPAIR TABLE ronnai_trusted.lst;
MSCK REPAIR TABLE ronnai_trusted.ndvi;
MSCK REPAIR TABLE ronnai_trusted.buildings;
MSCK REPAIR TABLE ronnai_trusted.grid;


-- ---------------------------------------------------------------------
-- [3] ตรวจผล / check (v3, ปี 2025): 77 ชุมชน × 3 รัศมี × 13 ช่วงเวลา = 3003 แถว (lst/ndvi)
--     buildings = 77 × 3 × ANNUAL = 231 แถว  (lst อาจน้อยกว่า 3003 ได้ถ้ามีแถวถูกกักใน quarantine/)
--     expect 3003 rows for lst/ndvi and 231 for buildings, 77 communities each
-- ---------------------------------------------------------------------
SELECT 'lst' AS src, count(*) AS n_rows, count(DISTINCT community_id) AS n_communities
FROM ronnai_trusted.lst WHERE year = 2025
UNION ALL
SELECT 'ndvi', count(*), count(DISTINCT community_id)
FROM ronnai_trusted.ndvi WHERE year = 2025
UNION ALL
SELECT 'buildings', count(*), count(DISTINCT community_id)
FROM ronnai_trusted.buildings WHERE year = 2025;


-- ---------------------------------------------------------------------
-- [4] ดูตัวอย่าง / sample rows (acceptance ของ Issue #14)
-- ---------------------------------------------------------------------
SELECT * FROM ronnai_trusted.lst LIMIT 10;
SELECT * FROM ronnai_trusted.ndvi LIMIT 10;
SELECT * FROM ronnai_trusted.buildings LIMIT 10;
