-- =============================================================================
-- serving: ดัชนีความเร่งด่วน (Heat Priority Index) ต่อ ชุมชน × รัศมี × ช่วงเวลา × ปี
-- รันโดย Lambda ronnai-publish-batch (ขั้น PublishServing ของ state machine หลัง VerifyCurated ผ่าน)
-- อ่าน   : ronnai_curated.community_metrics (v3 long)
-- เขียน  : ผลถูกแปลงเป็น s3://<bucket>/serving/metrics.json ให้ API อ่าน (API ไม่ยิง Athena เอง)
--
-- "ชุมชนไหนควรแก้ก่อน" = ร้อน (LST สูง) + เขียวน้อย (NDVI ต่ำ) + อาคารแน่น (builtup_pct สูง)
--   lst_pr   = percent_rank ของ lst_mean        (ร้อนกว่า  -> ใกล้ 1)
--   green_pr = percent_rank ของ ndvi_mean DESC  (เขียวน้อย -> ใกล้ 1)
--   dense_pr = percent_rank ของ builtup_pct     (อาคารแน่น -> ใกล้ 1)
--   priority_score = 100 × (1·lst_pr + 1·green_pr + 1·dense_pr) / 3     <- ปรับน้ำหนักได้ที่ CTE scored
--   tier: high >= 66.67 | moderate >= 33.33 | low < 33.33 | nodata = ค่าไม่ครบ (เมฆบัง)
-- ช่วงเวลา: ANNUAL, 01-12 (จาก curated) และ HOT/RAINY/COOL (เฉลี่ยจากรายเดือน คำนวณในไฟล์นี้)
-- เทียบกันเฉพาะในกลุ่ม (year, period, radius_m) เดียวกัน
-- คุณภาพ: ค่า LST/NDVI ที่ valid_pixel_ratio < 0.5 ไม่ใช้จัดอันดับ (ค่านอก 15–70°C ถูกกักตั้งแต่ validate แล้ว)
-- รันเองใน Athena ได้ (workgroup ronnai-wg) เป็น SELECT อย่างเดียว ไม่แก้ข้อมูล
-- =============================================================================
WITH
base_m AS (
  SELECT community_id, radius_m, period, year,
         CASE WHEN lst_valid_pixel_ratio  >= 0.5 THEN lst_mean  END AS lst_mean,
         CASE WHEN lst_valid_pixel_ratio  >= 0.5 THEN lst_p90   END AS lst_p90,
         CASE WHEN ndvi_valid_pixel_ratio >= 0.5 THEN ndvi_mean END AS ndvi_mean,
         CASE WHEN ndvi_valid_pixel_ratio >= 0.5 THEN green_ratio END AS green_ratio,
         builtup_pct, building_count, lst_n_scenes AS lst_scenes, ndvi_n_scenes AS ndvi_scenes
  FROM ronnai_curated.community_metrics
),
-- รายฤดู: เฉลี่ยจากค่ารายเดือนที่ผ่านเกณฑ์คุณภาพ (เดือนที่เมฆบังไม่ถูกนับ) ฤดูหนาว = ม.ค.-ก.พ. + พ.ย.-ธ.ค. ของปีเดียวกัน
season_map (month, season) AS (
  VALUES ('01', 'COOL'), ('02', 'COOL'), ('03', 'HOT'), ('04', 'HOT'), ('05', 'HOT'), ('06', 'RAINY'),
         ('07', 'RAINY'), ('08', 'RAINY'), ('09', 'RAINY'), ('10', 'RAINY'), ('11', 'COOL'), ('12', 'COOL')
),
base_s AS (
  SELECT b.community_id, b.radius_m, m.season AS period, b.year,
         avg(b.lst_mean) AS lst_mean, avg(b.lst_p90) AS lst_p90,
         avg(b.ndvi_mean) AS ndvi_mean, avg(b.green_ratio) AS green_ratio,
         max(b.builtup_pct) AS builtup_pct, max(b.building_count) AS building_count,
         sum(b.lst_scenes) AS lst_scenes, sum(b.ndvi_scenes) AS ndvi_scenes
  FROM base_m b
  JOIN season_map m ON m.month = b.period
  GROUP BY b.community_id, b.radius_m, m.season, b.year
),
base AS (
  SELECT * FROM base_m
  UNION ALL
  SELECT * FROM base_s
),
ranked AS (
  SELECT community_id, radius_m, period, year,
         percent_rank() OVER (PARTITION BY year, period, radius_m ORDER BY lst_mean)       AS lst_pr,
         percent_rank() OVER (PARTITION BY year, period, radius_m ORDER BY ndvi_mean DESC) AS green_pr,
         percent_rank() OVER (PARTITION BY year, period, radius_m ORDER BY builtup_pct)    AS dense_pr,
         count(*)       OVER (PARTITION BY year, period, radius_m)                         AS n_ranked
  FROM base
  WHERE lst_mean IS NOT NULL AND ndvi_mean IS NOT NULL AND builtup_pct IS NOT NULL
),
scored AS (
  SELECT r.*, 100.0 * (1 * lst_pr + 1 * green_pr + 1 * dense_pr) / 3 AS priority_score
  FROM ranked r
),
final AS (
  SELECT s.*, rank() OVER (PARTITION BY year, period, radius_m ORDER BY priority_score DESC) AS priority_rank
  FROM scored s
)
SELECT b.community_id, b.radius_m, b.period, b.year,
       round(b.lst_mean, 3)    AS lst_mean,
       round(b.lst_p90, 3)     AS lst_p90,
       round(b.ndvi_mean, 4)   AS ndvi_mean,
       round(b.green_ratio, 4) AS green_ratio,
       round(b.builtup_pct, 3) AS builtup_pct,
       b.building_count, b.lst_scenes, b.ndvi_scenes,
       round(f.lst_pr, 4)   AS lst_pr,
       round(f.green_pr, 4) AS green_pr,
       round(f.dense_pr, 4) AS dense_pr,
       round(f.priority_score, 2) AS priority_score,
       f.priority_rank,
       f.n_ranked,
       CASE WHEN f.priority_score IS NULL   THEN 'nodata'
            WHEN f.priority_score >= 66.67 THEN 'high'
            WHEN f.priority_score >= 33.33 THEN 'moderate'
            ELSE 'low' END AS tier
FROM base b
LEFT JOIN final f ON f.community_id = b.community_id AND f.radius_m = b.radius_m
                 AND f.period = b.period AND f.year = b.year
ORDER BY b.year, b.period, b.radius_m, f.priority_rank
