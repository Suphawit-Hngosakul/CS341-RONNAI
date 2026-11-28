-- =============================================================================
-- serving: กริด 90 ม. ต่อ ช่อง × ช่วงเวลา × ปี  (ชั้นแผนที่ความร้อนบนเว็บ)
-- ช่วงเวลา (period) มี 4 รูปแบบ: ANNUAL | HOT RAINY COOL | 01..12 | YYYY-MM-DD (รายฉาก) แต่ละค่าคิดคะแนนแยกกัน
-- รันโดย Lambda ronnai-publish-batch (ขั้น PublishServing) -> s3://<bucket>/serving/grid/values_<ปี>_<ช่วงเวลา>.json
-- อ่าน : ronnai_trusted.grid  (กริดไม่ผูกกับชุมชน จึงไม่มีตาราง curated แยก ข้อมูลผ่าน validate ตาม contracts/grid.yaml แล้ว)
--
-- คุณภาพ: LST ใช้เมื่อ lst_valid_ratio >= 0.5 และอยู่ใน 15-70°C (นอกช่วง = เมฆหลงเหลือ contract แค่ WARN ไว้)
--         NDVI/NDBI ใช้เมื่อ s2_valid_ratio >= 0.5
-- คะแนนความเปราะบางต่อช่อง (เทียบภายใน ปี × ช่วงเวลา เดียวกัน, 4 ปัจจัยน้ำหนักเท่ากัน):
--   100 × (rank(LST สูง) + rank(NDVI ต่ำ) + rank(NDBI สูง) + rank(% อาคารสูง)) / 4
-- =============================================================================
WITH
base AS (
  SELECT cell_id, period, year,
         CASE WHEN lst_valid_ratio >= 0.5 AND lst_mean BETWEEN 15 AND 70 THEN lst_mean END AS lst_mean,
         CASE WHEN s2_valid_ratio  >= 0.5 THEN ndvi_mean END AS ndvi_mean,
         CASE WHEN s2_valid_ratio  >= 0.5 THEN ndbi_mean END AS ndbi_mean,
         builtup_pct
  FROM ronnai_trusted.grid
),
ranked AS (
  SELECT cell_id, period, year,
         percent_rank() OVER (PARTITION BY year, period ORDER BY lst_mean)       AS lst_pr,
         percent_rank() OVER (PARTITION BY year, period ORDER BY ndvi_mean DESC) AS green_pr,
         percent_rank() OVER (PARTITION BY year, period ORDER BY ndbi_mean)      AS ndbi_pr,
         percent_rank() OVER (PARTITION BY year, period ORDER BY builtup_pct)    AS dense_pr
  FROM base
  WHERE lst_mean IS NOT NULL AND ndvi_mean IS NOT NULL AND ndbi_mean IS NOT NULL AND builtup_pct IS NOT NULL
)
SELECT b.cell_id, b.period, b.year,
       round(b.lst_mean, 2)    AS lst_mean,
       round(b.ndvi_mean, 3)   AS ndvi_mean,
       round(b.ndbi_mean, 3)   AS ndbi_mean,
       round(b.builtup_pct, 1) AS builtup_pct,
       round(100.0 * (r.lst_pr + r.green_pr + r.ndbi_pr + r.dense_pr) / 4, 1) AS priority_score
FROM base b
LEFT JOIN ranked r ON r.cell_id = b.cell_id AND r.period = b.period AND r.year = b.year
ORDER BY b.year, b.period, b.cell_id
