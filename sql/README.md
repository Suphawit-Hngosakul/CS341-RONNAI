# sql/ — Trusted (Glue) + Curated (Iceberg) วิธีรัน

ลำดับใน Athena: `trusted (Parquet) → ลงทะเบียนใน Glue → MERGE → curated (Iceberg)`

Athena รันได้ **ทีละ 1 statement** อย่าวางทั้งไฟล์ ให้คัดลอกทีละบล็อกตามเลข `[1] [2] ...` ในแต่ละไฟล์
เปิด Athena console เลือก region us-east-1, workgroup **`ronnai-wg`**

## ขั้นที่ 1: ลงทะเบียนตาราง trusted (glue_trusted.sql, Issue #14)

ทำให้ Parquet ที่ `validate_gate.py` เขียนลง `trusted/` query ได้ใน Athena (database **`ronnai_trusted`**)

| บล็อก | ทำอะไร | รันกี่ครั้ง |
|---|---|---|
| [1] | `CREATE EXTERNAL TABLE IF NOT EXISTS` 3 ตาราง | ครั้งเดียว (รันซ้ำไม่เสียหาย) |
| [2] | `MSCK REPAIR TABLE` โหลด partition `year=` | ทุกครั้งที่มีปีใหม่ใน `trusted/` |
| [3] | นับแถว / ชุมชน ต่อแหล่ง ปี 2026 | หลัง [2] ทุกครั้ง |
| [4] | `SELECT * ... LIMIT 10` ดูตัวอย่าง (acceptance #14) | ตามต้องการ |

### ผลที่ควรได้จากบล็อก [3] (v3, ปี 2025)

| src | n_rows | n_communities |
|---|---|---|
| lst | 3003 (หรือน้อยกว่าเล็กน้อยถ้ามีแถวถูกกัก) | 77 |
| ndvi | 3003 | 77 |
| buildings | 231 | 77 |

(77 ชุมชน × 3 รัศมี × 13 ช่วงเวลา = 3003 แถว อาคารมีแค่ ANNUAL = 231) ถ้าได้ 0 แถว ให้ตรวจว่ารันบล็อก [2] แล้ว และมีไฟล์ใน `trusted/SOURCE/year=2025/`

### ตาราง

| ตาราง | คอลัมน์ | location |
|---|---|---|
| `ronnai_trusted.lst` | `community_id` string, `radius_m` bigint, `period` string, `zone_type` string, `lst_mean` double, `lst_p90` double, `valid_pixel_ratio` double, `n_scenes` bigint, `batch_id` string, `year` int (partition) | `s3://BUCKET/trusted/lst/` |
| `ronnai_trusted.ndvi` | `community_id` string, `radius_m` bigint, `period` string, `zone_type` string, `ndvi_mean` double, `green_ratio` double, `valid_pixel_ratio` double, `n_scenes` bigint, `batch_id` string, `year` int (partition) | `s3://BUCKET/trusted/ndvi/` |
| `ronnai_trusted.buildings` | `community_id` string, `radius_m` bigint, `period` string, `zone_type` string, `builtup_pct` double, `building_count` bigint, `batch_id` string, `year` int (partition) | `s3://BUCKET/trusted/buildings/` |

`BUCKET` = `cs341-ronnai-<AWS account id>` ถ้าใช้ account อื่นให้แก้ `LOCATION` ในบล็อก [1]

### หมายเหตุ

- คอลัมน์จำนวนเต็มต้องเป็น **`bigint`** เพราะ Parquet เก็บเป็น int64 ถ้าประกาศเป็น `int` Athena จะ `SELECT` ไม่ผ่าน (type mismatch)
- `year` มาจาก partition ใน path (`year=YYYY/`) ไม่ได้อยู่ในไฟล์ query ที่กรอง `WHERE year = 2026` จึงสแกนเฉพาะ partition นั้น
- เลือกเขียน DDL เองแทน Glue Crawler เพราะ type คงที่ (crawler อาจเดา type ผิดหรือเปลี่ยนเอง), รันซ้ำได้ผลเหมือนเดิม (reproducible, อยู่ใน git) และไม่มีค่าใช้จ่ายของ crawler

## ขั้นที่ 2: Curated (Iceberg)

สร้างตาราง curated จาก trusted ด้วย Athena: `trusted (Parquet) → MERGE → curated (Iceberg)`

### ตารางที่ได้

| ไฟล์ | ตาราง | 1 แถวคือ | key | แถวที่คาด (ปี 2026) | location |
|---|---|---|---|---|---|
| `curated_merge.sql` | `ronnai_curated.community_metrics` (v3) | ชุมชน × รัศมี × ช่วงเวลา × ปี (long) | (community_id, radius_m, period, year) | 3003 | `s3://cs341-ronnai-<account>/curated/community_metrics/` |

แหล่งไหนไม่มีข้อมูลของชุมชนนั้น คอลัมน์ของแหล่งนั้นจะเป็น NULL (FULL OUTER JOIN ไม่ทิ้งแถว)

### ต้องมีก่อนรัน

1. ตาราง trusted ครบ 3 ตาราง: `ronnai_trusted.lst`, `ronnai_trusted.ndvi`, `ronnai_trusted.buildings` (รัน `glue_trusted.sql` บล็อก [1]–[2] ใน [ขั้นที่ 1](#ขั้นที่-1-ลงทะเบียนตาราง-trusted-glue_trustedsql-issue-14) แล้ว)
2. ข้อมูลใน `trusted/` มาจาก gate ที่ผ่านแล้ว (`validate_gate.py`)
3. เปิด Athena console เลือก region us-east-1, workgroup **`ronnai-wg`**, database **`ronnai_curated`**

### ขั้นตอน

Athena รันได้ **ทีละ 1 statement** อย่าวางทั้งไฟล์ ให้คัดลอกทีละบล็อกตามเลข `[1] [2] ...` ใน `curated_merge.sql`

| บล็อก | ทำอะไร | รันกี่ครั้ง |
|---|---|---|
| [1] | `CREATE TABLE IF NOT EXISTS` ตาราง Iceberg | ครั้งเดียว (รันซ้ำไม่เสียหาย) |
| [2] | `MERGE INTO` จากตาราง trusted ทั้ง 3 | รันซ้ำได้ ผลเหมือนเดิม |
| [3] | ตรวจผล: จำนวนแถว, key ซ้ำ, แถวที่มีค่าครบ | หลัง MERGE ทุกครั้ง |
| [4] | ดูตัวอย่างข้อมูล | ตามต้องการ |

### ผลที่ควรได้จากบล็อก [3]

`total = 3003`, `distinct_keys = 3003`, `annual_complete = 231` (`monthly_complete` น้อยกว่าได้ เพราะเดือนที่เมฆบังเป็น NULL)

ถ้าไม่เท่านี้ ให้ตรวจก่อนว่าตาราง trusted มีแถวครบต่อแหล่ง (`glue_trusted.sql` บล็อก [3]) และรัน `MSCK REPAIR TABLE` แล้ว

### ปรับค่า

- **ปีอื่น:** แก้ `year = 2026` ในบล็อก [2] ทั้ง 3 จุด (ตอนรันผ่าน pipeline `transform_function` แทนเป็นปีของ batch ให้เอง)
- **bucket อื่น:** แก้ `LOCATION` ในบล็อก [1]

### หมายเหตุ

- MERGE ต้องมีตาราง trusted ก่อน จึงต้องทำ trusted ให้เสร็จก่อน curated
- SQL ชุดนี้ทดสอบ logic กับ DuckDB จำลอง ยังไม่ได้ยืนยันกับ Athena จริง: ถ้า `CREATE TABLE` หรือ `MERGE` ขึ้น error ให้เก็บข้อความ error ไว้

## ขั้นที่ 3: Serving (คะแนนความเร่งด่วน ให้ API/เว็บ)

`sql/serving/community_priority.sql` เป็น `SELECT` อย่างเดียวบน `ronnai_curated.community_metrics` รันโดยขั้น **PublishServing**
ของ state machine (Lambda `ronnai-publish-batch`) แล้วเขียนผลเป็น `s3://<bucket>/serving/metrics.json` ให้ API อ่าน
(API ไม่ยิง Athena เอง จึงตอบเร็วและไม่เสียค่าสแกนซ้ำทุกครั้งที่เปิดเว็บ)

`priority_score = 100 × (percent_rank(LST) + percent_rank(−NDVI) + percent_rank(builtup_pct)) / 3`
เทียบภายใน (ปี, ช่วงเวลา, รัศมี) เดียวกัน แบ่งระดับ high ≥ 66.67, moderate ≥ 33.33, low ต่ำกว่านั้น แถวที่ LST/NDVI มี `valid_pixel_ratio < 0.5` = nodata
ปรับน้ำหนักได้ที่ CTE `scored` รันเองใน Athena ได้เพื่อดูผล

### กริด 90 ม.

`sql/serving/grid_cells.sql` อ่าน `ronnai_trusted.grid` (สร้างโดย `sql/glue_trusted.sql` [1d]) กรอง LST ที่เมฆบัง
(`lst_valid_ratio < 0.5` หรือนอก 15–70°C) และ NDVI/NDBI ที่ `s2_valid_ratio < 0.5`
แล้วคิดคะแนนต่อช่อง `100 × (rank(LST) + rank(−NDVI) + rank(NDBI) + rank(% อาคาร)) / 4` เทียบภายในปี × ช่วงเวลา
(ช่วงเวลา = `ANNUAL`, ฤดู `HOT`/`RAINY`/`COOL`, เดือน `01`–`12` หรือวันที่ดาวเทียมผ่าน `YYYY-MM-DD`)
publish แยกเป็น `serving/grid/values_<ปี>_<ช่วงเวลา>.json` ให้ API `/grid?year=&period=`
กริดไม่ผูกกับชุมชน จึงไม่มีตาราง curated และไม่ผ่าน TransformCurated/VerifyCurated
