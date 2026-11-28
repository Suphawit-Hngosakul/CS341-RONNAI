// เรียก API จริง  —  URL อ่านจาก /config.json (เขียนโดย ./infra/ronnai_aws.sh web) จึงไม่ต้อง build ใหม่เมื่อ API เปลี่ยน
import { communityPeriod } from "./period-selector";
import type { CommunityDetail, CommunityList, GridValues, Meta, Selection } from "./types";

let baseUrl: string | null = null;

export async function loadConfig(): Promise<string> {
  if (baseUrl !== null) return baseUrl;
  const res = await fetch("./config.json", { cache: "no-store" });
  if (!res.ok) throw new Error("โหลด config.json ไม่ได้ (รัน ./infra/ronnai_aws.sh web หรือสร้าง public/config.json)");
  const cfg = (await res.json()) as { apiBaseUrl?: string };
  if (!cfg.apiBaseUrl) throw new Error("config.json ไม่มี apiBaseUrl");
  baseUrl = cfg.apiBaseUrl.replace(/\/+$/, "");
  return baseUrl;
}

const cache = new Map<string, Promise<unknown>>();

async function get<T>(path: string, params: Record<string, string | number | undefined> = {}): Promise<T> {
  const base = await loadConfig();
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") qs.set(k, String(v));
  const url = `${base}${path}${qs.toString() ? `?${qs}` : ""}`;
  if (!cache.has(url)) {
    const p = fetch(url).then(async (r) => {
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error((body as { error?: string }).error || `HTTP ${r.status} ${path}`);
      return body;
    });
    p.catch(() => cache.delete(url)); // ลองใหม่ได้ถ้าพัง
    cache.set(url, p);
  }
  return cache.get(url) as Promise<T>;
}

// คะแนนชุมชนมีแค่รายเดือน/ทั้งปี: แปลงรายฉาก/รายฤดูเป็นช่วงที่ใกล้สุด (ดู period-selector.ts)
const sel = (s: Selection) => ({ year: s.year, period: communityPeriod(s), radius: s.radius });

export const api = {
  meta: () => get<Meta>("/meta"),
  communities: (s: Selection) => get<CommunityList>("/communities", sel(s)),
  community: (id: string, s: Selection) => get<CommunityDetail>(`/communities/${encodeURIComponent(id)}`, sel(s)),
  zones: (radius?: number) => get<GeoJSON.FeatureCollection>("/data/communities.geojson", { radius }),
  buildings: (community?: string) => get<GeoJSON.FeatureCollection>("/data/buildings.geojson", { community }),
  gridCells: () => get<GeoJSON.FeatureCollection>("/data/grid.geojson"),
  grid: (s: Selection) => get<GridValues>("/grid", { year: s.year, period: s.period }),
};
