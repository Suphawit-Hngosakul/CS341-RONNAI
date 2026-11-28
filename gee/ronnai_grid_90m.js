// ============================================================
// RONNAI · กริด 90 ม. คลุมเขตหลักสี่ : LST + NDVI + NDBI + % อาคาร
// ช่วงเวลา 4 รูปแบบ (คอลัมน์ period_type) ให้เว็บเลือกดู:
//   annual : ANNUAL                        ทั้งปี
//   season : HOT / RAINY / COOL            ฤดูร้อน มี.ค.-พ.ค. / ฤดูฝน มิ.ย.-ต.ค. / ฤดูหนาว ม.ค.-ก.พ. + พ.ย.-ธ.ค. (ปีเดียวกัน)
//   month  : 01 .. 12                      รายเดือน
//   scene  : YYYY-MM-DD                    วันที่ Landsat ผ่าน (เฉพาะวันที่ส่วนที่ไม่มีเมฆ >= SCENE_MIN_CLEAR ของพื้นที่)
// -> grid_<ปี>.csv      ส่งเข้า pipeline (incoming/) เหมือน lst/ndvi/buildings  (contract: contracts/grid.yaml)
// -> grid_90m.geojson   รูปทรงช่องกริด วางที่ gee/grid_90m.geojson (export ครั้งเดียว)
//
// การตัดเมฆ/CRS เหมือน ronnai_community_zonal.js
// 1 ช่อง = 90 × 90 ม. = 3 × 3 พิกเซล Landsat
// ============================================================

// ---------- 0. ตั้งค่า ----------
var BASE = 'projects/turnkey-tribute-511903-t6/assets/';
var AOI_ASSET = BASE + 'laksi_boundary';    // ขอบเขตเขตหลักสี่
var YEARS      = [2025];
var CELL_M     = 90;
var CRS        = 'EPSG:32647';
var BLDG_CONF_MIN = 0.7;
var BLDG_SCALE    = 5;         // เมตร (% อาคารต่อช่อง)
var SCENE_MIN_CLEAR = 0.4;     // รายฉาก: ต้องมีพิกเซลไม่ติดเมฆ >= 40% ของพื้นที่ ไม่งั้นข้ามวันนั้น
var S2_WINDOW_DAYS  = 7;       // รายฉาก: NDVI/NDBI ใช้ Sentinel-2 ช่วง ±7 วันรอบวันที่ Landsat ผ่าน

// ---------- 1. กริด ----------
var area = ee.FeatureCollection(AOI_ASSET).geometry();
var proj = ee.Projection(CRS).atScale(CELL_M);

// coveringGrid ให้ id เป็นเลขคอลัมน์/แถว เช่น "1234,-567" -> cell_id "g1234_m567" (ไม่มีจุลภาคใน CSV)
var cells = area.coveringGrid(proj).filterBounds(area).map(function (f) {
  var id = ee.String(f.id()).replace(',', '_', 'g').replace('-', 'm', 'g');
  return ee.Feature(f.geometry(), {cell_id: ee.String('g').cat(id), grid_size_m: CELL_M});
});
print('จำนวนช่องกริด', cells.size());
Map.centerObject(area, 13);
Map.addLayer(cells.style({color: '555555', fillColor: '00000000', width: 0.5}), {}, 'กริด 90 ม.');

// ---------- 2. % อาคารต่อช่อง (ภาพนิ่ง ใช้ค่าเดียวกันทุกช่วงเวลา) ----------
var bld = ee.FeatureCollection('GOOGLE/Research/open-buildings/v3/polygons')
  .filterBounds(area).filter(ee.Filter.gte('confidence', BLDG_CONF_MIN));
var built = ee.Image().byte().paint(bld, 1).unmask(0).rename('built');
var cellsB = built.reduceRegions({collection: cells, reducer: ee.Reducer.mean(),
                                  scale: BLDG_SCALE, crs: CRS, tileScale: 8})
  .map(function (f) { return f.set('builtup_pct', ee.Number(f.get('mean')).multiply(100)); });

// ---------- 3. ภาพดาวเทียม ----------
function lstMasked(img) {                                     // Landsat 8/9 C2 L2
  var clear = img.select('QA_PIXEL').bitwiseAnd(30).eq(0);
  return img.select('ST_B10').multiply(0.00341802).add(149.0).subtract(273.15)
    .rename('lst_mean').updateMask(clear);
}

function s2Masked(img) {                                      // Sentinel-2 L2A (SCL)
  var scl = img.select('SCL');
  var clear = scl.neq(0).and(scl.neq(1)).and(scl.neq(3))
    .and(scl.neq(8)).and(scl.neq(9)).and(scl.neq(10)).and(scl.neq(11));
  var ndvi = img.normalizedDifference(['B8', 'B4']).rename('ndvi_mean');
  var ndbi = img.normalizedDifference(['B11', 'B8']).rename('ndbi_mean');   // สิ่งปลูกสร้าง: SWIR1 vs NIR
  return ndvi.addBands(ndbi).updateMask(clear);
}

var LANDSAT = ee.ImageCollection('LANDSAT/LC08/C02/T1_L2')
  .merge(ee.ImageCollection('LANDSAT/LC09/C02/T1_L2')).filterBounds(area);
var S2 = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED').filterBounds(area);

// เดือนที่ไม่มีภาพเลย -> ภาพว่าง (ทุกแถบ masked) แทน error
function medianOrEmpty(col, bands) {
  var empty = ee.Image.constant(bands.map(function () { return 0; })).rename(bands).updateMask(0);
  return ee.Image(ee.Algorithms.If(col.size().gt(0), col.median().select(bands), empty));
}

// สัดส่วนพิกเซลที่มีภาพใช้ได้อย่างน้อย 1 ภาพ (ไม่มีภาพ -> 0)
function validRatio(col, band, name) {
  return ee.Image(ee.Algorithms.If(col.size().gt(0),
    col.select(band).count().gt(0).unmask(0), ee.Image.constant(0))).rename(name);
}

// ตัวกรองวันที่ของแต่ละช่วงเวลา (ฤดูหนาวมี 2 ช่วงในปีเดียวกัน)
function range(y, m1, m2) {      // เดือน m1..m2 (รวม)
  return ee.Filter.date(ee.Date.fromYMD(y, m1, 1), ee.Date.fromYMD(y, m2, 1).advance(1, 'month'));
}
function pad2(n) { return (n < 10 ? '0' : '') + n; }

function periodsOf(year) {
  var out = [{type: 'annual', id: 'ANNUAL', lf: range(year, 1, 12)}];
  out.push({type: 'season', id: 'HOT',   lf: range(year, 3, 5)});
  out.push({type: 'season', id: 'RAINY', lf: range(year, 6, 10)});
  out.push({type: 'season', id: 'COOL',  lf: ee.Filter.or(range(year, 1, 2), range(year, 11, 12))});
  for (var m = 1; m <= 12; m++) out.push({type: 'month', id: pad2(m), lf: range(year, m, m)});
  out.forEach(function (p) { p.sf = p.lf; });                 // Sentinel-2 ใช้ช่วงเดียวกัน
  return out;
}

// รายฉาก: วันที่ Landsat ผ่านที่ส่วนไม่มีเมฆ >= SCENE_MIN_CLEAR ของพื้นที่ (ประเมินที่ 90 ม. เร็วพอ)
function scenesOf(year) {
  var col = LANDSAT.filter(range(year, 1, 12)).map(function (img) {
    var clear = img.select('QA_PIXEL').bitwiseAnd(30).eq(0).rename('c');
    var frac = clear.reduceRegion({reducer: ee.Reducer.mean(), geometry: area, scale: 90, maxPixels: 1e9}).get('c');
    return img.set({clear_frac: frac, date: img.date().format('YYYY-MM-dd')});
  }).filter(ee.Filter.gte('clear_frac', SCENE_MIN_CLEAR));
  var dates = col.aggregate_array('date').distinct().sort().getInfo();     // รายการวันที่ (ฝั่ง client)
  print('รายฉาก ' + year + ': ' + dates.length + ' วัน', dates);
  return dates.map(function (d) {
    var day = ee.Date(d);
    return {type: 'scene', id: d,
            lf: ee.Filter.date(day, day.advance(1, 'day')),
            sf: ee.Filter.date(day.advance(-S2_WINDOW_DAYS, 'day'), day.advance(S2_WINDOW_DAYS + 1, 'day'))};
  });
}

function gridTable(year, p) {
  var lRaw = LANDSAT.filter(p.lf);
  var sRaw = S2.filter(p.sf);
  var lCol = lRaw.map(lstMasked);
  var sCol = sRaw.map(s2Masked);
  var img = ee.Image.cat([
    medianOrEmpty(lCol, ['lst_mean']),
    validRatio(lCol, 'lst_mean', 'lst_valid_ratio'),
    medianOrEmpty(sCol, ['ndvi_mean', 'ndbi_mean']),
    validRatio(sCol, 'ndvi_mean', 's2_valid_ratio')
  ]);
  var fc = cellsB.map(function (f) {
    return f.set({period_type: p.type, period: p.id, year: year,
                  lst_scenes: lRaw.size(), s2_scenes: sRaw.size()});
  });
  return img.reduceRegions({collection: fc, reducer: ee.Reducer.mean(), scale: 30, crs: CRS, tileScale: 4});
}

// ---------- 4. รวม + export ----------
var all = ee.FeatureCollection([]);
var nPeriods = 0;
YEARS.forEach(function (y) {
  var ps = periodsOf(y).concat(scenesOf(y));
  nPeriods += ps.length;
  ps.forEach(function (p) { all = all.merge(gridTable(y, p)); });
});

var COLS = ['cell_id', 'period_type', 'period', 'year', 'grid_size_m',
            'lst_mean', 'lst_valid_ratio', 'lst_scenes',
            'ndvi_mean', 'ndbi_mean', 's2_valid_ratio', 's2_scenes', 'builtup_pct'];

print('ต้องได้ = จำนวนช่อง × ' + nPeriods + ' ช่วงเวลา แถว', cells.size().multiply(nPeriods));
print('ตัวอย่าง (ANNUAL)', gridTable(YEARS[0], periodsOf(YEARS[0])[0]).limit(3));

var tag = YEARS.join('_');
Export.table.toDrive({
  collection: all, description: 'ronnai_grid_' + tag, folder: 'GEE_exports',
  fileNamePrefix: 'grid_' + tag, fileFormat: 'CSV', selectors: COLS});
Export.table.toDrive({                                         // รูปทรงกริด: export ครั้งเดียวพอ (ไม่ขึ้นกับปี)
  // แปลงเป็น EPSG:4326 (องศา) ให้แผนที่บนเว็บใช้ได้ตรง (กริดสร้างใน EPSG:32647 = เมตร)
  collection: cells.map(function (f) { return ee.Feature(f.geometry().transform('EPSG:4326', 0.1), {cell_id: f.get('cell_id')}); }),
  description: 'ronnai_grid_90m_geojson', folder: 'GEE_exports',
  fileNamePrefix: 'grid_90m', fileFormat: 'GeoJSON'});
