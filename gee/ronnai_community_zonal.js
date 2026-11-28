// ============================================================
// RONNAI · M1 · LST (#4) + NDVI (#5) + อาคาร (#6)   [เวอร์ชัน Voronoi + รายเดือน]
// Zonal stats ต่อ "ชุมชน × รัศมี(150/200/300) × ช่วงเวลา(01-12, ANNUAL) × ปี"
// -> CSV 3 ไฟล์ (lst, ndvi, buildings) ส่งเข้า ingestion
//
// credit: อ้างอิง/ดัดแปลงจากโค้ดของอาจารย์หมู  <-- ใส่ชื่อ/ลิงก์จริงตรงนี้
//
// ต่างจากเวอร์ชันเดิม:
//  - asset communities2 = โซน Voronoi สำเร็จรูป 77 ชุมชน × 3 รัศมี = 231 polygon
//    (ไม่มีการ buffer ในสคริปต์แล้ว ใช้ geometry จาก asset ตรงๆ)
//  - คอลัมน์ buffer_m -> radius_m (รัศมีสูงสุดของโซน ไม่ใช่ระยะขยายจากขอบ)
//  - เพิ่มคอลัมน์ period ('01'..'12' หรือ 'ANNUAL') และ zone_type
// ============================================================

// ---------- 0. ตั้งค่า ----------
var BASE = 'projects/turnkey-tribute-511903-t6/assets/';
var COMM_ASSET   = BASE + 'communities2';  // โซน Voronoi (อัปจาก communities2.csv)
var COMM_ID_PROP = 'community_id';

var YEARS      = [2025];     // เปลี่ยนเป็น [2026] ได้ แต่ ธ.ค. 2026 ยังไม่ครบ (n_scenes = 0 -> ค่า Null)
var ZONE_TYPE  = 'voronoi';  // ต้องตรงกับ allowed_values ของ zone_type ใน contracts ทั้ง 3 ไฟล์
var CRS        = 'EPSG:32647';
var GREEN_NDVI = 0.3;        // เกณฑ์ green_ratio

// อาคาร: Google Open Buildings v3 (ภาพนิ่ง ไม่ผูกกับปี -> period = 'ANNUAL' เสมอ)
var BUILDINGS_ASSET = null;  // ถ้าใช้ไฟล์อาคารของตัวเอง ใส่ asset ID (ไม่ใช้ตัวกรอง confidence)
var BLDG_CONF_MIN   = 0.7;
var BLDG_SCALE      = 5;     // เมตร
var COMPUTE_BUILDING_COUNT = true;  // ถ้ายัง internal error ให้ตั้ง false

// ---------- 1. โซนชุมชน (231 polygon) ----------
var zonesFC = ee.FeatureCollection(COMM_ASSET);
// กัน CSV ที่มี BOM: ชื่อ property จะเป็น '\uFEFFcommunity_id'
var ID_KEY = zonesFC.first().propertyNames().getInfo().filter(function (p) {
  return p.replace(/^\uFEFF/, '') === COMM_ID_PROP;
})[0];
if (!ID_KEY) { throw new Error('ไม่พบ property ' + COMM_ID_PROP + ' ใน ' + COMM_ASSET); }

zonesFC = zonesFC.map(function (f) {
  return ee.Feature(f.geometry(), {
    community_id: f.get(ID_KEY),
    radius_m: ee.Number(f.get('radius_m')),
    zone_type: ZONE_TYPE
  });
});
var zonesGeom = zonesFC.geometry().bounds();   // ใช้ bounds เพื่อให้ filterBounds เร็ว
Map.centerObject(zonesGeom, 12);

print('จำนวนโซน (ต้อง 231 = 77 x 3)', zonesFC.size());
print('community_id ไม่ว่าง (ต้อง 231)', zonesFC.filter(ee.Filter.notNull(['community_id'])).size());
print('จำนวน community_id ไม่ซ้ำ (ต้อง 77)', zonesFC.aggregate_count_distinct('community_id'));
print('โซนต่อรัศมี (ต้อง 77 ทุกค่า)', zonesFC.aggregate_histogram('radius_m'));

// ---------- 2. ช่วงเวลา: 12 เดือน + ทั้งปี ----------
function pad2(n) { return (n < 10 ? '0' : '') + n; }
function periodsOf(year) {
  var out = [];
  for (var m = 1; m <= 12; m++) {
    var s = ee.Date.fromYMD(year, m, 1);
    out.push({id: pad2(m), start: s, end: s.advance(1, 'month')});   // end exclusive
  }
  out.push({id: 'ANNUAL', start: ee.Date.fromYMD(year, 1, 1), end: ee.Date.fromYMD(year + 1, 1, 1)});
  return out;
}

// ใส่ key ต่อโซน + n_scenes (จำนวนภาพที่ทับโซนนั้นในช่วงเวลานี้)
function keyedZones(rawCol, year, periodId) {
  return zonesFC.map(function (f) {
    return f.set({
      period: periodId,
      year: year,
      n_scenes: rawCol.filterBounds(f.geometry()).size()
    });
  });
}

// ---------- 3. LST: Landsat 8+9 C2 L2 ----------
function lstMasked(img) {
  var clear = img.select('QA_PIXEL').bitwiseAnd(30).eq(0);  // dilated cloud, cirrus, cloud, shadow
  return img.select('ST_B10').multiply(0.00341802).add(149.0).subtract(273.15)
    .rename('lst_c').updateMask(clear);
}

function lstTable(year, p) {
  var raw = ee.ImageCollection('LANDSAT/LC08/C02/T1_L2')
    .merge(ee.ImageCollection('LANDSAT/LC09/C02/T1_L2'))
    .filterDate(p.start, p.end)
    .filterBounds(zonesGeom);
  var col   = raw.map(lstMasked);
  var lst   = col.median().rename('lst_c');
  var valid = col.count().gt(0).unmask(0).rename('valid');

  var fc = keyedZones(raw, year, p.id);
  var a = ee.Image.cat([lst, valid]).reduceRegions({
    collection: fc, reducer: ee.Reducer.mean(), scale: 30, crs: CRS, tileScale: 4});
  var b = lst.reduceRegions({
    collection: a, reducer: ee.Reducer.percentile([90]), scale: 30, crs: CRS, tileScale: 4});
  return b.map(function (f) {
    return f.set({lst_mean: f.get('lst_c'), lst_p90: f.get('p90'),
                  valid_pixel_ratio: f.get('valid')});
  });
}

// ---------- 4. NDVI: Sentinel-2 L2A (SCL mask) ----------
function ndviMasked(img) {
  var scl = img.select('SCL');
  var clear = scl.neq(0).and(scl.neq(1)).and(scl.neq(3))
    .and(scl.neq(8)).and(scl.neq(9)).and(scl.neq(10)).and(scl.neq(11));
  return img.normalizedDifference(['B8', 'B4']).rename('ndvi').updateMask(clear);
}

function ndviTable(year, p) {
  var raw = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED')
    .filterDate(p.start, p.end)
    .filterBounds(zonesGeom);
  var col   = raw.map(ndviMasked);
  var ndvi  = col.median().rename('ndvi');
  var green = ndvi.gt(GREEN_NDVI).rename('green');
  var valid = col.count().gt(0).unmask(0).rename('valid');

  var fc = keyedZones(raw, year, p.id);
  var a = ee.Image.cat([ndvi, green, valid]).reduceRegions({
    collection: fc, reducer: ee.Reducer.mean(), scale: 10, crs: CRS, tileScale: 4});
  return a.map(function (f) {
    return f.set({ndvi_mean: f.get('ndvi'), green_ratio: f.get('green'),
                  valid_pixel_ratio: f.get('valid')});
  });
}

// ---------- 5. อาคาร (คงที่ ไม่ขึ้นกับเดือน) ----------
var bldRegion = zonesGeom.buffer(100, 10);

function buildingsFC() {
  if (BUILDINGS_ASSET) {
    return ee.FeatureCollection(BUILDINGS_ASSET).filterBounds(bldRegion);
  }
  return ee.FeatureCollection('GOOGLE/Research/open-buildings/v3/polygons')
    .filterBounds(bldRegion)
    .filter(ee.Filter.gte('confidence', BLDG_CONF_MIN));
}

function bldgTable(year) {
  var bld = buildingsFC();
  var built = ee.Image().byte().paint(bld, 1).unmask(0).rename('built');
  var fc = zonesFC.map(function (f) { return f.set({period: 'ANNUAL', year: year}); });
  var r = built.reduceRegions({
    collection: fc, reducer: ee.Reducer.mean(), scale: BLDG_SCALE, crs: CRS, tileScale: 8});
  r = r.map(function (f) {
    return f.set('builtup_pct', ee.Number(f.get('mean')).multiply(100));
  });
  if (!COMPUTE_BUILDING_COUNT) { return r; }
  var cent = bld.map(function (b) { return ee.Feature(b.geometry().centroid(1), {n: 1}); });
  var cnt = cent.reduceToImage(['n'], ee.Reducer.sum()).unmask(0).rename('cnt');
  var c = cnt.reduceRegions({
    collection: r, reducer: ee.Reducer.sum(), scale: BLDG_SCALE, crs: CRS, tileScale: 8});
  return c.map(function (f) {
    return f.set('building_count', ee.Number(f.get('sum')).round());
  });
}

// ---------- 6. รวมทุกปี × ช่วงเวลา ----------
var lstAll = ee.FeatureCollection([]);
var ndviAll = ee.FeatureCollection([]);
var bldgAll = ee.FeatureCollection([]);
YEARS.forEach(function (y) {
  periodsOf(y).forEach(function (p) {
    lstAll  = lstAll.merge(lstTable(y, p));
    ndviAll = ndviAll.merge(ndviTable(y, p));
  });
  bldgAll = bldgAll.merge(bldgTable(y));
});

var LST_COLS  = ['community_id', 'radius_m', 'period', 'year', 'zone_type',
                 'lst_mean', 'lst_p90', 'valid_pixel_ratio', 'n_scenes'];
var NDVI_COLS = ['community_id', 'radius_m', 'period', 'year', 'zone_type',
                 'ndvi_mean', 'green_ratio', 'valid_pixel_ratio', 'n_scenes'];
var BLDG_COLS = ['community_id', 'radius_m', 'period', 'year', 'zone_type',
                 'builtup_pct', 'building_count'];

// ---------- 7. ตรวจเบื้องต้น (ก่อนกด RUN export) ----------
print('LST/NDVI ต้องได้ = 231 x 13 x ' + YEARS.length + ' แถว',
      zonesFC.size().multiply(13 * YEARS.length));
print('ตัวอย่าง LST (ม.ค.)', lstTable(YEARS[0], periodsOf(YEARS[0])[0]).limit(3));
print('ตัวอย่าง NDVI (ANNUAL)', ndviTable(YEARS[0], periodsOf(YEARS[0])[12]).limit(3));
print('จำนวนอาคารในพื้นที่ศึกษา (ต้องเป็นหลักพัน-หมื่น ไม่ใช่ 0)', buildingsFC().size());
print('ตัวอย่างอาคาร', bldgTable(YEARS[0]).limit(3));

Map.addLayer(zonesFC.filter(ee.Filter.eq('radius_m', 200)).style(
  {color: 'orange', fillColor: '00000000'}), {}, 'โซน 200 ม.');

// ---------- 8. Export CSV (กด RUN ในแท็บ Tasks) ----------
// 3 งาน: lst 3,003 แถว / ndvi 3,003 แถว / buildings 231 แถว ต่อ 1 ปี
// ถ้า timeout ให้ลด YEARS ทีละปี หรือรันทีละงานใน Tasks
var tag = YEARS.join('_');
Export.table.toDrive({
  collection: lstAll, description: 'ronnai_lst_' + tag, folder: 'GEE_exports',
  fileNamePrefix: 'lst_' + tag, fileFormat: 'CSV', selectors: LST_COLS});
Export.table.toDrive({
  collection: ndviAll, description: 'ronnai_ndvi_' + tag, folder: 'GEE_exports',
  fileNamePrefix: 'ndvi_' + tag, fileFormat: 'CSV', selectors: NDVI_COLS});
Export.table.toDrive({
  collection: bldgAll, description: 'ronnai_buildings_' + tag, folder: 'GEE_exports',
  fileNamePrefix: 'buildings_' + tag, fileFormat: 'CSV', selectors: BLDG_COLS});