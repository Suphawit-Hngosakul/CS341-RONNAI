-- community_metrics: curated v3 แบบ long (1 แถว = ชุมชน × รัศมี × ช่วงเวลา × ปี)
-- รันใน Athena: workgroup = ronnai-wg, database = ronnai_curated  (รันทีละคำสั่ง ตามเลข [1] [2] ...)
-- ต้องทำ #10 (ตาราง ronnai_trusted.lst / ndvi / buildings แบบ v3: radius_m + period) ให้ผ่านก่อน
-- key = (community_id, radius_m, period, year)  คาดว่ามี 77 × 3 × 13 = 3003 แถวต่อปี
--   radius_m = 150 / 200 / 300 (รัศมีสูงสุดของโซน Voronoi)   period = '01'..'12' (รายเดือน) หรือ 'ANNUAL'
-- อาคารเป็นภาพนิ่ง (trusted.buildings มีแค่ period = 'ANNUAL') จึงใส่ค่าเดียวกันให้ทุกช่วงเวลาของ ชุมชน × รัศมี นั้น
-- เดือนที่เมฆบัง: lst_* / ndvi_* เป็น NULL ได้ (verify ตรวจความครบเฉพาะแถว ANNUAL)
-- zone_type (#33) = เวอร์ชันโซนของ GEE (voronoi) transform_function ตรวจก่อน MERGE ว่า 3 แหล่งเป็นค่าเดียวกัน
-- ตาราง v2 (community_heat: buffer 300/500 เป็นคอลัมน์) เลิกใช้แล้ว ไม่ถูกแตะ จะ DROP ทิ้งก็ได้
-- ถ้าใช้ bucket อื่น แก้ LOCATION ใน [1] (deploy/view แทนให้เอง)
-- ปีใน [2] เขียนเป็น year = 2026 ไว้ให้ transform_function แทนด้วยปีของ batch (รันเองใน console ให้แก้ทั้ง 3 จุด)

-- ================================================================ [1] สร้างตาราง Iceberg (รันครั้งเดียว)
CREATE TABLE IF NOT EXISTS ronnai_curated.community_metrics (
  community_id            string,
  year                    int,
  radius_m                int,
  period                  string,
  zone_type               string,
  lst_mean                double,
  lst_p90                 double,
  lst_valid_pixel_ratio   double,
  lst_n_scenes            bigint,
  ndvi_mean               double,
  green_ratio             double,
  ndvi_valid_pixel_ratio  double,
  ndvi_n_scenes           bigint,
  builtup_pct             double,
  building_count          bigint,
  updated_at              timestamp
)
PARTITIONED BY (year)
LOCATION 's3://cs341-ronnai-730667596562/curated/community_metrics/'
TBLPROPERTIES ('table_type' = 'ICEBERG', 'format' = 'parquet');

-- ================================================================ [2] MERGE (รันซ้ำได้ ผลเหมือนเดิม)
-- รวม key จากทั้ง 3 แหล่ง (UNION) แล้ว LEFT JOIN ค่าของแต่ละแหล่ง -> แหล่งไหนไม่มีค่า คอลัมน์ของแหล่งนั้นเป็น NULL (ไม่ทิ้งแถว)
MERGE INTO ronnai_curated.community_metrics AS t
USING (
  WITH
  l AS (
    SELECT community_id, CAST(radius_m AS int) AS radius_m, period, year, max(zone_type) AS zone_type,
      max(lst_mean) AS lst_mean, max(lst_p90) AS lst_p90,
      max(valid_pixel_ratio) AS lst_valid_pixel_ratio, max(n_scenes) AS lst_n_scenes
    FROM ronnai_trusted.lst WHERE year = 2026 GROUP BY community_id, radius_m, period, year
  ),
  n AS (
    SELECT community_id, CAST(radius_m AS int) AS radius_m, period, year, max(zone_type) AS zone_type,
      max(ndvi_mean) AS ndvi_mean, max(green_ratio) AS green_ratio,
      max(valid_pixel_ratio) AS ndvi_valid_pixel_ratio, max(n_scenes) AS ndvi_n_scenes
    FROM ronnai_trusted.ndvi WHERE year = 2026 GROUP BY community_id, radius_m, period, year
  ),
  b AS (
    SELECT community_id, CAST(radius_m AS int) AS radius_m, year, max(zone_type) AS zone_type,
      max(builtup_pct) AS builtup_pct, max(building_count) AS building_count
    FROM ronnai_trusted.buildings WHERE year = 2026 GROUP BY community_id, radius_m, year
  ),
  k AS (
    SELECT community_id, radius_m, period, year FROM l
    UNION
    SELECT community_id, radius_m, period, year FROM n
    UNION
    SELECT community_id, radius_m, 'ANNUAL' AS period, year FROM b
  )
  SELECT
    k.community_id, k.year, k.radius_m, k.period,
    coalesce(l.zone_type, n.zone_type, b.zone_type) AS zone_type,
    l.lst_mean, l.lst_p90, l.lst_valid_pixel_ratio, l.lst_n_scenes,
    n.ndvi_mean, n.green_ratio, n.ndvi_valid_pixel_ratio, n.ndvi_n_scenes,
    b.builtup_pct, b.building_count
  FROM k
  LEFT JOIN l ON l.community_id = k.community_id AND l.radius_m = k.radius_m AND l.period = k.period AND l.year = k.year
  LEFT JOIN n ON n.community_id = k.community_id AND n.radius_m = k.radius_m AND n.period = k.period AND n.year = k.year
  LEFT JOIN b ON b.community_id = k.community_id AND b.radius_m = k.radius_m AND b.year = k.year
) AS s
ON t.community_id = s.community_id AND t.radius_m = s.radius_m AND t.period = s.period AND t.year = s.year
WHEN MATCHED AND (
     t.zone_type IS DISTINCT FROM s.zone_type
  OR t.lst_mean IS DISTINCT FROM s.lst_mean
  OR t.lst_p90 IS DISTINCT FROM s.lst_p90
  OR t.lst_valid_pixel_ratio IS DISTINCT FROM s.lst_valid_pixel_ratio
  OR t.lst_n_scenes IS DISTINCT FROM s.lst_n_scenes
  OR t.ndvi_mean IS DISTINCT FROM s.ndvi_mean
  OR t.green_ratio IS DISTINCT FROM s.green_ratio
  OR t.ndvi_valid_pixel_ratio IS DISTINCT FROM s.ndvi_valid_pixel_ratio
  OR t.ndvi_n_scenes IS DISTINCT FROM s.ndvi_n_scenes
  OR t.builtup_pct IS DISTINCT FROM s.builtup_pct
  OR t.building_count IS DISTINCT FROM s.building_count
) THEN UPDATE SET
  zone_type = s.zone_type,
  lst_mean = s.lst_mean,
  lst_p90 = s.lst_p90,
  lst_valid_pixel_ratio = s.lst_valid_pixel_ratio,
  lst_n_scenes = s.lst_n_scenes,
  ndvi_mean = s.ndvi_mean,
  green_ratio = s.green_ratio,
  ndvi_valid_pixel_ratio = s.ndvi_valid_pixel_ratio,
  ndvi_n_scenes = s.ndvi_n_scenes,
  builtup_pct = s.builtup_pct,
  building_count = s.building_count,
  updated_at = current_timestamp
WHEN NOT MATCHED THEN INSERT (
  community_id, year, radius_m, period, zone_type, lst_mean, lst_p90, lst_valid_pixel_ratio, lst_n_scenes, ndvi_mean, green_ratio, ndvi_valid_pixel_ratio, ndvi_n_scenes, builtup_pct, building_count, updated_at
) VALUES (
  s.community_id, s.year, s.radius_m, s.period, s.zone_type, s.lst_mean, s.lst_p90, s.lst_valid_pixel_ratio, s.lst_n_scenes, s.ndvi_mean, s.green_ratio, s.ndvi_valid_pixel_ratio, s.ndvi_n_scenes, s.builtup_pct, s.building_count, current_timestamp
);

-- ================================================================ [3] ตรวจผล
-- คาดว่า: total = 3003, distinct_keys = 3003, annual_complete = 231 (77 × 3 แถว ANNUAL ที่มีค่าครบ LST/NDVI/อาคาร)
SELECT
  count(*) AS total,
  count(DISTINCT concat(community_id, '|', cast(radius_m AS varchar), '|', period, '|', cast(year AS varchar))) AS distinct_keys,
  count_if(period = 'ANNUAL' AND lst_mean IS NOT NULL AND ndvi_mean IS NOT NULL AND builtup_pct IS NOT NULL) AS annual_complete,
  count_if(period <> 'ANNUAL' AND lst_mean IS NOT NULL AND ndvi_mean IS NOT NULL) AS monthly_complete
FROM ronnai_curated.community_metrics;

-- ================================================================ [4] ดูตัวอย่าง
SELECT * FROM ronnai_curated.community_metrics WHERE period = 'ANNUAL' ORDER BY community_id, radius_m LIMIT 10;
