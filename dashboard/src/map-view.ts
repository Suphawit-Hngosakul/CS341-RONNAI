// แผนที่ MapLibre: โซนชุมชน (ระบายสีตามตัวชี้วัด) + อาคาร 3D (fill-extrusion จาก /data/buildings.geojson)
import maplibregl, { type ExpressionSpecification, type GeoJSONSource, type MapGeoJSONFeature } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { TIER, fmt } from "./community-priority";
import type { CommunityItem, MapMetric } from "./types";

const FALLBACK_CENTER: [number, number] = [100.5755, 13.878]; // เขตหลักสี่ (ทับพื้นที่อาคารอ้างอิง)
const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

interface MetricStyle {
  label: string;
  stops: [number, string][];
  unit: string;
  digits: number;
}

const METRICS: Record<Exclude<MapMetric, "tier">, MetricStyle> = {
  priority_score: { label: "คะแนนความเร่งด่วน", unit: "", digits: 0, stops: [[0, "#10b981"], [50, "#f59e0b"], [100, "#b91c1c"]] },
  lst_mean: { label: "LST (°C)", unit: "°C", digits: 1, stops: [[0, "#2c7bb6"], [0.5, "#ffffbf"], [1, "#d7191c"]] },
  ndvi_mean: { label: "NDVI", unit: "", digits: 2, stops: [[0, "#a16207"], [0.5, "#fde68a"], [1, "#15803d"]] },
  builtup_pct: { label: "อาคาร (% พื้นที่)", unit: "%", digits: 0, stops: [[0, "#ede9fe"], [0.5, "#a78bfa"], [1, "#4c1d95"]] },
};

export interface MapHandlers {
  onSelect: (id: string) => void;
}

export function createMap(container: string, h: MapHandlers) {
  const map = new maplibregl.Map({
    container,
    center: FALLBACK_CENTER,
    zoom: 14,
    pitch: 50,
    bearing: -15,
    maxPitch: 75,
    attributionControl: { compact: true },
    style: {
      version: 8,
      glyphs: "https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf",
      sources: {
        osm: {
          type: "raster",
          tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
          tileSize: 256,
          maxzoom: 19,
          attribution: "© OpenStreetMap contributors",
        },
        imagery: {
          type: "raster",
          tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
          tileSize: 256,
          maxzoom: 19,
          attribution: "Imagery © Esri",
        },
      },
      layers: [
        { id: "osm", type: "raster", source: "osm", paint: { "raster-saturation": -0.6, "raster-opacity": 0.9 } },
        { id: "imagery", type: "raster", source: "imagery", layout: { visibility: "none" } },
      ],
    },
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");

  let items = new Map<string, CommunityItem>();
  let zones: GeoJSON.FeatureCollection = EMPTY;
  let metric: MapMetric = "tier";
  let selected: string | null = null;
  let buildingsLinked = false; // อาคารถูกผูกกับชุมชนแล้วหรือยัง (ต้องมีขอบเขตโซน) ถ้ายัง ไม่ทำอาคารอื่นเป็นสีเทา
  let buildingsBounds: [[number, number], [number, number]] | null = null;
  let ranges: Record<string, [number, number]> = {};
  const ready = new Promise<void>((res) => map.on("load", () => res()));

  ready.then(() => {
    map.addSource("zones", { type: "geojson", data: EMPTY });
    map.addSource("points", { type: "geojson", data: EMPTY });
    map.addSource("buildings", { type: "geojson", data: EMPTY });

    map.addLayer({ id: "zones-fill", type: "fill", source: "zones", paint: { "fill-color": "#94a3b8", "fill-opacity": 0.35 } });
    map.addLayer({ id: "zones-line", type: "line", source: "zones", paint: { "line-color": "#334155", "line-width": 0.8, "line-opacity": 0.6 } });
    map.addLayer({
      id: "buildings-3d",
      type: "fill-extrusion",
      source: "buildings",
      paint: {
        "fill-extrusion-color": buildingColor(null),
        "fill-extrusion-height": ["coalesce", ["get", "height_m"], 3.2],
        "fill-extrusion-base": 0,
        "fill-extrusion-opacity": 0.88,
      },
    });
    map.addLayer({
      id: "zones-selected",
      type: "line",
      source: "zones",
      filter: ["==", ["get", "community_id"], ""],
      paint: { "line-color": "#0f172a", "line-width": 3.5 },
    });
    map.addLayer({
      id: "points",
      type: "circle",
      source: "points",
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 12, 5, 16, 9],
        "circle-color": "#94a3b8",
        "circle-stroke-color": "#fff",
        "circle-stroke-width": 1.5,
      },
    });
    map.addLayer({
      id: "point-labels",
      type: "symbol",
      source: "points",
      minzoom: 13.5,
      // ป้ายใช้รหัสชุมชน (ฟอนต์ของ glyph server ไม่มีอักษรไทย)
      layout: { "text-field": ["get", "community_id"], "text-size": 11, "text-offset": [0, 1.2], "text-font": ["Open Sans Semibold"] },
      paint: { "text-color": "#0f172a", "text-halo-color": "#fff", "text-halo-width": 1.4 },
    });

    for (const layer of ["zones-fill", "points"]) {
      map.on("click", layer, (e) => {
        const id = e.features?.[0]?.properties?.community_id as string | undefined;
        if (id) h.onSelect(id);
      });
      map.on("mouseenter", layer, () => (map.getCanvas().style.cursor = "pointer"));
      map.on("mouseleave", layer, () => (map.getCanvas().style.cursor = ""));
    }
    map.on("click", "buildings-3d", (e) => {
      const f = e.features?.[0] as MapGeoJSONFeature | undefined;
      if (!f) return;
      const p = f.properties as Record<string, string | number>;
      new maplibregl.Popup({ closeButton: true, maxWidth: "260px" })
        .setLngLat(e.lngLat)
        .setHTML(
          `<div class="pop"><b>${p.bldg_id ?? "อาคาร"}</b><table>
            <tr><td>จำนวนชั้น</td><td>${p.floors ?? "—"}</td></tr>
            <tr><td>ความสูง</td><td>${fmt(Number(p.height_m), 1, " ม.")}</td></tr>
            <tr><td>พื้นที่หลังคา</td><td>${fmt(Number(p.area_sqm), 0, " ตร.ม.")}</td></tr>
            <tr><td>ชุมชน</td><td>${p.community_id || "นอกโซนชุมชน"}</td></tr></table></div>`,
        )
        .addTo(map);
    });
  });

  function buildingColor(sel: string | null): ExpressionSpecification {
    const byFloors: ExpressionSpecification = ["step", ["coalesce", ["get", "floors"], 1], "#fde68a", 3, "#f97316", 6, "#b91c1c"];
    return sel && buildingsLinked ? ["case", ["==", ["get", "community_id"], sel], byFloors, "#cbd5e1"] : byFloors;
  }

  function colorExpr(): ExpressionSpecification {
    if (metric === "tier") {
      return ["match", ["get", "tier"], "high", TIER.high.color, "moderate", TIER.moderate.color, "low", TIER.low.color, TIER.nodata.color];
    }
    const m = METRICS[metric];
    const [lo, hi] = metric === "priority_score" ? [0, 100] : ranges[metric] ?? [0, 1];
    const stops = m.stops.flatMap(([t, c]) => [metric === "priority_score" ? t : lo + t * (hi - lo || 1), c]);
    return [
      "case",
      ["==", ["coalesce", ["get", metric], "none"], "none"],
      TIER.nodata.color,
      ["interpolate", ["linear"], ["to-number", ["get", metric]], ...stops] as ExpressionSpecification,
    ] as ExpressionSpecification;
  }

  function legendHtml(): string {
    if (metric === "tier") {
      return (["high", "moderate", "low", "nodata"] as const)
        .map((t) => `<span class="legend-chip"><span class="sw" style="background:${TIER[t].color}"></span>${TIER[t].short}</span>`)
        .join("");
    }
    const m = METRICS[metric];
    const [lo, hi] = metric === "priority_score" ? [0, 100] : ranges[metric] ?? [0, 1];
    const grad = m.stops.map(([t, c]) => `${c} ${metric === "priority_score" ? t : t * 100}%`).join(",");
    return `<span>${lo.toFixed(m.digits)}${m.unit}</span><span class="bar" style="background:linear-gradient(90deg,${grad})"></span><span>${hi.toFixed(m.digits)}${m.unit}</span>`;
  }

  function computeRanges() {
    ranges = {};
    for (const k of ["lst_mean", "ndvi_mean", "builtup_pct"] as const) {
      const vals = [...items.values()].map((i) => i[k]).filter((v): v is number => typeof v === "number").sort((a, b) => a - b);
      if (vals.length) ranges[k] = [vals[Math.floor(vals.length * 0.02)], vals[Math.ceil(vals.length * 0.98) - 1]];
    }
  }

  function render() {
    if (!map.getSource("zones")) return;
    const enrich = (id: string) => {
      const it = items.get(id);
      return it
        ? { tier: it.tier, priority_score: it.priority_score, lst_mean: it.lst_mean, ndvi_mean: it.ndvi_mean, builtup_pct: it.builtup_pct, label: it.name || id }
        : { tier: "nodata", label: id };
    };
    const zf = zones.features.map((f) => ({ ...f, properties: { ...f.properties, ...enrich(String(f.properties?.community_id)) } }));
    const pts = [...items.values()]
      .filter((i) => typeof i.lon === "number" && typeof i.lat === "number")
      .map((i) => ({ type: "Feature" as const, geometry: { type: "Point" as const, coordinates: [i.lon!, i.lat!] }, properties: { community_id: i.community_id, ...enrich(i.community_id) } }));
    (map.getSource("zones") as GeoJSONSource).setData({ type: "FeatureCollection", features: zf });
    (map.getSource("points") as GeoJSONSource).setData({ type: "FeatureCollection", features: pts });
    const c = colorExpr();
    map.setPaintProperty("zones-fill", "fill-color", c);
    map.setPaintProperty("points", "circle-color", c);
  }

  return {
    map,
    ready,
    legendHtml,
    async setData(list: CommunityItem[], zoneFc: GeoJSON.FeatureCollection) {
      await ready;
      items = new Map(list.map((i) => [i.community_id, i]));
      zones = zoneFc;
      computeRanges();
      render();
    },
    async setBuildings(fc: GeoJSON.FeatureCollection) {
      await ready;
      buildingsLinked = fc.features.some((f) => f.properties?.community_id);
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const f of fc.features) {
        const g = f.geometry as GeoJSON.Polygon;
        for (const [x, y] of g?.coordinates?.[0] ?? []) {
          x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
        }
      }
      if (Number.isFinite(x0)) buildingsBounds = [[x0, y0], [x1, y1]];
      (map.getSource("buildings") as GeoJSONSource).setData(fc);
      map.setPaintProperty("buildings-3d", "fill-extrusion-color", buildingColor(selected));
    },
    async fitAll() {
      await ready;
      const xs: number[] = [];
      const ys: number[] = [];
      for (const i of items.values()) {
        if (i.bbox) xs.push(i.bbox[0], i.bbox[2]), ys.push(i.bbox[1], i.bbox[3]);
        else if (typeof i.lon === "number" && typeof i.lat === "number") xs.push(i.lon), ys.push(i.lat);
      }
      if (xs.length > 1) map.fitBounds([[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]], { padding: 40, duration: 0, pitch: 45, maxZoom: 16 });
      else if (buildingsBounds) map.fitBounds(buildingsBounds, { padding: 30, duration: 0, pitch: 45 });
    },
    setMetric(m: MapMetric) {
      metric = m;
      render();
    },
    async select(id: string | null) {
      await ready;
      selected = id;
      map.setFilter("zones-selected", ["==", ["get", "community_id"], id ?? ""]);
      map.setPaintProperty("buildings-3d", "fill-extrusion-color", buildingColor(selected));
      const it = id ? items.get(id) : undefined;
      if (it?.bbox) map.fitBounds([[it.bbox[0], it.bbox[1]], [it.bbox[2], it.bbox[3]]], { padding: 60, pitch: 55, maxZoom: 17.5, duration: 900 });
      else if (it?.lon !== undefined && it.lat !== undefined) map.flyTo({ center: [it.lon, it.lat], zoom: 16.5, pitch: 55 });
    },
    setVisible(layer: "zones" | "buildings" | "points", on: boolean) {
      const ids = layer === "zones" ? ["zones-fill", "zones-line", "zones-selected"] : layer === "buildings" ? ["buildings-3d"] : ["points", "point-labels"];
      for (const l of ids) if (map.getLayer(l)) map.setLayoutProperty(l, "visibility", on ? "visible" : "none");
    },
    setBasemap(b: "osm" | "imagery") {
      map.setLayoutProperty("osm", "visibility", b === "osm" ? "visible" : "none");
      map.setLayoutProperty("imagery", "visibility", b === "imagery" ? "visible" : "none");
    },
    toggleTilt(): boolean {
      const flat = map.getPitch() > 5;
      map.easeTo({ pitch: flat ? 0 : 55, bearing: flat ? 0 : -15, duration: 600 });
      return flat;
    },
  };
}

export type MapView = ReturnType<typeof createMap>;
