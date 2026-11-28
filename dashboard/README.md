# dashboard/ — หน้าเว็บ RONNAI (CS341 ความร้อนในชุมชน)

Vite + TypeScript + MapLibre GL (แผนที่ + อาคาร 3D) + ECharts อ่านข้อมูลจาก API (`function/api_function`) เท่านั้น

```bash
# พัฒนาในเครื่อง (ไม่ต้องเปิด lab): รัน pipeline จำลอง + API ที่ localhost:8787 ก่อน
python infra/tools/local_api.py          # จาก root ของ repo (pip install -r requirements-dev.txt)
cd dashboard && npm install && npm run dev

# ขึ้น AWS: build + อัป S3 + ใส่ URL ของ API จริงให้เอง
./infra/ronnai_aws.sh web
```

URL ของ API อ่านจาก `config.json` ตอนเปิดเว็บ: ตอน dev ใช้ `public/config.json` (localhost) บน S3 สคริปต์ `web` เขียนทับให้

| ไฟล์ | หน้าที่ |
|---|---|
| `src/main.ts` | เริ่มระบบ, เชื่อมแท็บ/ตัวเลือก/แผนที่/รายชื่อ/แผงรายละเอียด |
| `src/api.ts` | อ่าน config.json แล้วเรียก API (มี cache) |
| `src/types.ts` | ชนิดข้อมูลที่ API ส่งกลับ |
| `src/period-selector.ts` | ตัวเลือก ปี / ช่วงเวลา (ทั้งปี, ม.ค.–ธ.ค.) / รัศมี (150/200/300 ม.) |
| `src/map-view.ts` | MapLibre: กริด 90 ม. (LST/NDVI/NDBI/% อาคาร/คะแนน ตามปี-เดือน), โซนชุมชน, อาคาร 3D, เลือกชุมชน |
| `src/list-view.ts` | รายชื่อชุมชน + ค้นหา + กรองระดับ |
| `src/detail-view.ts` | แผงขวา: เหตุผล, แนวทาง, KPI, กราฟรายเดือน, เทียบรัศมี |
| `src/stats-view.ts` | แท็บจัดลำดับ: KPI, 10 อันดับ, scatter, ตาราง |
| `src/community-priority.ts` | ข้อความ/สี/แนวทางตามระดับความเร่งด่วน |
| `src/charts.ts` | ECharts แบบโหลดเฉพาะส่วนที่ใช้ |
