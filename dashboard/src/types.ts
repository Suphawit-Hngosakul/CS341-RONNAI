// ชนิดข้อมูลที่ API (function/api_function) ส่งกลับ

export type Tier = "high" | "moderate" | "low" | "nodata";

export interface Meta {
  updated_at: string;
  years: number[];
  periods: string[]; // "01".."12", "ANNUAL"
  radii: number[];
  counts: Record<string, number>;
  has_geometry: boolean;
  grid?: { available: boolean; cells: number; periods: Record<string, string[]> };
  score: { method: string; weights: { lst: number; green: number; density: number } };
}

export interface CommunityInfo {
  community_id: string;
  name?: string | null;
  district?: string | null;
  lon?: number;
  lat?: number;
  bbox?: [number, number, number, number];
  ref_buildings?: number;
  avg_floors?: number;
  max_height_m?: number;
  tall_buildings?: number;
}

export interface MetricRow {
  community_id: string;
  radius_m: number;
  period: string;
  year: number;
  lst_mean: number | null;
  lst_p90: number | null;
  ndvi_mean: number | null;
  green_ratio: number | null;
  builtup_pct: number | null;
  building_count: number | null;
  lst_scenes: number | null;
  ndvi_scenes: number | null;
  lst_pr: number | null;
  green_pr: number | null;
  dense_pr: number | null;
  priority_score: number | null;
  priority_rank: number | null;
  n_ranked: number | null;
  tier: Tier;
}

export type CommunityItem = CommunityInfo & MetricRow;

export interface CommunityList {
  year: number;
  period: string;
  radius_m: number;
  count: number;
  tiers: Partial<Record<Tier, number>>;
  updated_at: string;
  items: CommunityItem[];
}

export interface CommunityDetail {
  community: CommunityInfo;
  year: number;
  period: string;
  radius_m: number;
  current: MetricRow | null;
  series: MetricRow[];
  by_radius: MetricRow[];
}

export type PeriodKind = "annual" | "season" | "month" | "scene";

export interface Selection {
  year: number;
  kind: PeriodKind;
  period: string; // ช่วงเวลาของกริด: ANNUAL | HOT/RAINY/COOL | 01-12 | YYYY-MM-DD
  radius: number;
}

export type MapMetric = "tier" | "priority_score" | "lst_mean" | "ndvi_mean" | "builtup_pct";

export type GridField = "lst_mean" | "ndvi_mean" | "ndbi_mean" | "builtup_pct" | "priority_score";

export interface GridValues {
  year: number;
  period: string;
  fields: GridField[];
  stats: Record<GridField, { n: number; p02?: number; p98?: number }>;
  cells: Record<string, (number | null)[]>;
}
