import "./style.css";
import { api, loadConfig } from "./api";
import { resizeAll } from "./charts";
import { hide as hideDetail, renderDetail, showLoading } from "./detail-view";
import { createList } from "./list-view";
import { createMap } from "./map-view";
import { communityPeriod, initSelectors } from "./period-selector";
import { createStats } from "./stats-view";
import { periodLabel } from "./community-priority";
import type { CommunityList, GridField, MapMetric, Selection } from "./types";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

let sel: Selection;
let current: CommunityList | null = null;
let selectedId: string | null = null;

const mapView = createMap("map", { onSelect: (id) => select(id) });
const list = createList((id) => select(id));
const stats = createStats((id) => {
  switchTab("map");
  select(id);
});

function banner(msg: string | null) {
  const b = $("banner");
  b.classList.toggle("hidden", !msg);
  b.textContent = msg ?? "";
}

function switchTab(tab: string) {
  for (const b of document.querySelectorAll<HTMLButtonElement>("#tabs button")) b.classList.toggle("active", b.dataset.tab === tab);
  for (const s of document.querySelectorAll<HTMLElement>(".tab")) s.classList.toggle("active", s.id === `tab-${tab}`);
  requestAnimationFrame(() => {
    resizeAll();
    mapView.map.resize();
  });
}

async function select(id: string | null) {
  selectedId = id;
  list.select(id);
  mapView.select(id);
  history.replaceState(null, "", id ? `#${id}` : location.pathname + location.search);
  if (!id) return hideDetail();
  showLoading(id);
  try {
    renderDetail(await api.community(id, sel));
  } catch (e) {
    $("drawer-body").innerHTML = `<p class="err">${(e as Error).message}</p>`;
  }
}

async function loadSelection(first = false) {
  $("comm-note").textContent = "กำลังโหลดข้อมูลชุมชน…";
  try {
    const [data, zones] = await Promise.all([api.communities(sel), api.zones(sel.radius)]);
    current = data;
    await mapView.setData(data.items, zones);
    list.setItems(data.items);
    stats.render(data);
    const mapped = communityPeriod(sel) !== sel.period
      ? ` · ข้อมูลชุมชนมีแค่รายเดือน/ทั้งปี จึงใช้ "${periodLabel(communityPeriod(sel))}" แทน`
      : "";
    $("comm-note").textContent = (zones.features.length
      ? `โซน Voronoi รัศมี ${sel.radius} ม. · อัปเดต ${new Date(data.updated_at).toLocaleString("th-TH")}`
      : data.items.some((i) => typeof i.lon === "number")
        ? "ยังไม่มีขอบเขตโซน (gee/communities_voronoi.geojson) แสดงเป็นหมุดจากพิกัดใน master list"
        : "ยังไม่มีขอบเขตชุมชน/พิกัด (gee/communities_voronoi.geojson) แผนที่จึงแสดงเฉพาะอาคาร ส่วนรายชื่อ/ตาราง/กราฟใช้ได้ครบ") + mapped;
    $("legend").innerHTML = mapView.legendHtml();
    if (first) await mapView.fitAll();
    if (selectedId) await select(selectedId);
  } catch (e) {
    banner(`โหลดข้อมูลไม่ได้: ${(e as Error).message}`);
    $("comm-note").textContent = "—";
  }
}

let gridCells = 0;
async function loadGrid() {
  const note = $("grid-note");
  try {
    if (!gridCells) {
      const fc = await api.gridCells();
      gridCells = fc.features.length;
      await mapView.setGridCells(fc);
    }
    const v = await api.grid(sel);
    await mapView.setGridValues(v);
    note.textContent = `${periodLabel(v.period)} ${v.year} · มีค่า LST ${v.stats.lst_mean.n.toLocaleString()} / ${gridCells.toLocaleString()} ช่อง` +
      (v.stats.lst_mean.n < gridCells * 0.5 ? " (เดือนนี้เมฆบังมาก ลองเลือก \"ทั้งปี\")" : "");
  } catch (e) {
    await mapView.setGridValues(null);
    note.textContent = gridCells ? `ไม่มีข้อมูลกริดของ ${periodLabel(sel.period)} ${sel.year}` : (e as Error).message;
  }
  $("grid-legend").innerHTML = mapView.gridLegendHtml();
}

async function loadBuildings() {
  try {
    const fc = await api.buildings();
    await mapView.setBuildings(fc);
    const inZone = fc.features.filter((f) => f.properties?.community_id).length;
    $("bldg-note").textContent = `${fc.features.length.toLocaleString()} หลัง (อยู่ในโซนชุมชน ${inZone.toLocaleString()} หลัง) ความสูงจาก building.shp`;
  } catch (e) {
    $("bldg-note").textContent = (e as Error).message;
  }
}

async function boot() {
  // ปุ่ม/ตัวเลือกบนหน้า
  $("tabs").addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLButtonElement>("button[data-tab]");
    if (b) switchTab(b.dataset.tab!);
  });
  $("drawer-close").addEventListener("click", () => select(null));
  $<HTMLSelectElement>("basemap").addEventListener("change", (e) => mapView.setBasemap((e.target as HTMLSelectElement).value as "osm" | "imagery"));
  $<HTMLSelectElement>("map-metric").addEventListener("change", (e) => {
    mapView.setMetric((e.target as HTMLSelectElement).value as MapMetric);
    $("legend").innerHTML = mapView.legendHtml();
  });
  $<HTMLInputElement>("zones-on").addEventListener("change", (e) => {
    const on = (e.target as HTMLInputElement).checked;
    mapView.setVisible("zones", on);
    mapView.setVisible("points", on);
  });
  $<HTMLInputElement>("grid-on").addEventListener("change", (e) => mapView.setGridVisible((e.target as HTMLInputElement).checked));
  $<HTMLInputElement>("grid-opacity").addEventListener("input", (e) => mapView.setGridOpacity(Number((e.target as HTMLInputElement).value)));
  $<HTMLSelectElement>("grid-var").addEventListener("change", (e) => {
    mapView.setGridField((e.target as HTMLSelectElement).value as GridField);
    $("grid-legend").innerHTML = mapView.gridLegendHtml();
  });
  mapView.setGridVisible(true);
  $<HTMLInputElement>("bldg-on").addEventListener("change", (e) => mapView.setVisible("buildings", (e.target as HTMLInputElement).checked));
  $("bldg-tilt").addEventListener("click", () => {
    $("bldg-tilt").textContent = mapView.toggleTilt() ? "มุมมอง 3D" : "มุมมองบน 2D";
  });

  try {
    const base = await loadConfig();
    $("api-url").textContent = base;
    const meta = await api.meta();
    sel = initSelectors(meta, (s) => {
      sel = s;
      loadSelection();
      loadGrid();
    });
    selectedId = decodeURIComponent(location.hash.slice(1)) || null;
    const bldg = loadBuildings();
    loadGrid();
    await loadSelection(true);
    if (!meta.has_geometry) {
      await bldg; // ไม่มีขอบเขตชุมชน: ใช้ขอบเขตอาคารวางกล้องแทน
      await mapView.fitAll();
    }
    if (!current?.items.length) banner("API ตอบแล้วแต่ยังไม่มีข้อมูลชุมชน (รัน pipeline / publish)");
  } catch (e) {
    banner(`เชื่อมต่อ API ไม่ได้: ${(e as Error).message}`);
  }
}

boot();
