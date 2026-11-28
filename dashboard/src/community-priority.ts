// ตีความคะแนนความเร่งด่วน (priority_score) เป็นข้อความ/สี/ข้อเสนอสำหรับชุมชน
import type { MetricRow, Tier } from "./types";

export const TIER: Record<Tier, { label: string; short: string; color: string; theme: string }> = {
  high: { label: "ควรแก้ไขก่อน (เร่งด่วนสูง)", short: "สูง", color: "#ef4444", theme: "theme-red" },
  moderate: { label: "เฝ้าระวัง (ปานกลาง)", short: "ปานกลาง", color: "#f59e0b", theme: "theme-amber" },
  low: { label: "ต่ำกว่าเกณฑ์", short: "ต่ำ", color: "#10b981", theme: "theme-emerald" },
  nodata: { label: "ข้อมูลไม่พอ (เมฆบัง)", short: "ไม่มีข้อมูล", color: "#94a3b8", theme: "theme-slate" },
};

export const MONTHS_TH = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."];

export const SEASON_LABEL: Record<string, string> = {
  HOT: "ฤดูร้อน (มี.ค.–พ.ค.)",
  RAINY: "ฤดูฝน (มิ.ย.–ต.ค.)",
  COOL: "ฤดูหนาว (ม.ค.–ก.พ., พ.ย.–ธ.ค.)",
};

/** ANNUAL | HOT/RAINY/COOL | 01-12 | YYYY-MM-DD (วันที่ดาวเทียมผ่าน) -> ข้อความไทย */
export function periodLabel(p: string): string {
  if (p === "ANNUAL") return "ทั้งปี";
  if (SEASON_LABEL[p]) return SEASON_LABEL[p];
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(p);
  if (d) return `${Number(d[3])} ${MONTHS_TH[Number(d[2]) - 1]} ${d[1]}`;
  return MONTHS_TH[Number(p) - 1] ?? p;
}

export const fmt = (v: number | null | undefined, d = 1, unit = "") =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : `${v.toFixed(d)}${unit}`;

export const pct = (v: number | null | undefined, d = 0) => fmt(v === null || v === undefined ? v : v * 100, d, "%");

interface Factor {
  key: "lst" | "green" | "dense";
  pr: number;
  text: string;
}

export function factors(r: MetricRow): Factor[] {
  const out: Factor[] = [];
  if (r.lst_pr !== null)
    out.push({ key: "lst", pr: r.lst_pr, text: `ร้อนกว่า ${pct(r.lst_pr)} ของชุมชนอื่น (LST ${fmt(r.lst_mean, 1, "°C")})` });
  if (r.green_pr !== null)
    out.push({ key: "green", pr: r.green_pr, text: `พื้นที่สีเขียวน้อยกว่า ${pct(r.green_pr)} ของชุมชนอื่น (NDVI ${fmt(r.ndvi_mean, 2)})` });
  if (r.dense_pr !== null)
    out.push({ key: "dense", pr: r.dense_pr, text: `อาคารหนาแน่นกว่า ${pct(r.dense_pr)} ของชุมชนอื่น (${fmt(r.builtup_pct, 0, "%")} ของพื้นที่)` });
  return out.sort((a, b) => b.pr - a.pr);
}

const ACTIONS: Record<Factor["key"], { tag: string; title: string; text: string }> = {
  green: {
    tag: "พื้นที่สีเขียว",
    title: "เพิ่มร่มเงาและพื้นที่สีเขียว",
    text: "ปลูกไม้ยืนต้นริมทางเดิน/ลานกลางชุมชน, สวนแนวตั้ง, เปลี่ยนลานคอนกรีตเป็นพื้นซึมน้ำ",
  },
  dense: {
    tag: "อาคาร",
    title: "ลดความร้อนสะสมจากอาคาร",
    text: "หลังคาสีสะท้อนแสง (cool roof), ฉนวนหลังคา, เปิดช่องลมระหว่างอาคาร, กันสาด/ระแนงบังแดด",
  },
  lst: {
    tag: "พื้นผิว",
    title: "ลดอุณหภูมิพื้นผิว",
    text: "พื้นผิวสีอ่อน/วัสดุสะท้อนความร้อนบนถนนและลาน, หลังคาบังแดดจุดพักคอย, จุดน้ำดื่ม/พื้นที่หลบร้อน",
  },
};

export function actions(r: MetricRow) {
  return factors(r)
    .filter((f) => f.pr >= 0.5)
    .map((f) => ACTIONS[f.key]);
}

export function scoreColor(v: number | null): string {
  if (v === null) return TIER.nodata.color;
  return v >= 66.67 ? TIER.high.color : v >= 33.33 ? TIER.moderate.color : TIER.low.color;
}
