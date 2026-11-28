// ตัวเลือกบน header: ปี -> รูปแบบ (ทั้งปี / รายฤดู / รายเดือน / รายฉาก) -> ช่วงเวลา (ตามข้อมูลที่มีจริง) + รัศมีโซน
import { periodLabel } from "./community-priority";
import type { Meta, PeriodKind, Selection } from "./types";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

const KINDS: { kind: PeriodKind; label: string }[] = [
  { kind: "annual", label: "ทั้งปี" },
  { kind: "season", label: "รายฤดู" },
  { kind: "month", label: "รายเดือน" },
  { kind: "scene", label: "รายฉาก (วันที่ดาวเทียมผ่าน)" },
];

export function kindOf(p: string): PeriodKind {
  if (p === "ANNUAL") return "annual";
  if (p === "HOT" || p === "RAINY" || p === "COOL") return "season";
  return /^\d{4}-\d{2}-\d{2}$/.test(p) ? "scene" : "month";
}

/**
 * ข้อมูลชุมชน (คะแนน/รายชื่อ) มีแค่ รายเดือน + ทั้งปี:
 *   รายฉาก -> ใช้เดือนของวันนั้น   รายฤดู -> ใช้ทั้งปี
 */
export function communityPeriod(s: Selection): string {
  if (s.kind === "scene") return s.period.slice(5, 7);
  if (s.kind === "season") return "ANNUAL";
  return s.period;
}

export function initSelectors(meta: Meta, onChange: (s: Selection) => void): Selection {
  const year = $<HTMLSelectElement>("sel-year");
  const kind = $<HTMLSelectElement>("sel-kind");
  const period = $<HTMLSelectElement>("sel-period");
  const radius = $<HTMLSelectElement>("sel-radius");

  const gridYears = Object.keys(meta.grid?.periods ?? {}).map(Number);
  const years = [...new Set([...meta.years, ...gridYears])].sort();
  year.innerHTML = years.map((y) => `<option value="${y}">${y} (พ.ศ. ${y + 543})</option>`).join("");
  year.value = String(years[years.length - 1]);

  radius.innerHTML = meta.radii.map((r) => `<option value="${r}">${r} ม.</option>`).join("");
  radius.value = String(meta.radii.includes(200) ? 200 : meta.radii[0]);

  // ช่วงเวลาที่มีจริงของปีที่เลือก (รวมของชุมชน + กริด)
  const available = (): string[] => {
    const g = meta.grid?.periods?.[year.value] ?? [];
    return [...new Set([...meta.periods, ...g])];
  };

  const fillKinds = () => {
    const have = new Set(available().map(kindOf));
    const keep = kind.value;
    kind.innerHTML = KINDS.map((k) => `<option value="${k.kind}" ${have.has(k.kind) ? "" : "disabled"}>${k.label}${have.has(k.kind) ? "" : " (ยังไม่มีข้อมูล)"}</option>`).join("");
    kind.value = keep && have.has(keep as PeriodKind) ? keep : "annual";
  };

  const fillPeriods = () => {
    const ps = available().filter((p) => kindOf(p) === kind.value).sort();
    const order = ["HOT", "RAINY", "COOL"];
    if (kind.value === "season") ps.sort((a, b) => order.indexOf(a) - order.indexOf(b));
    const keep = period.value;
    period.innerHTML = ps.map((p) => `<option value="${p}">${periodLabel(p)}</option>`).join("");
    period.value = ps.includes(keep) ? keep : ps[0] ?? "ANNUAL";
    period.disabled = kind.value === "annual";
  };

  const read = (): Selection => ({
    year: Number(year.value),
    kind: kind.value as PeriodKind,
    period: period.value || "ANNUAL",
    radius: Number(radius.value),
  });

  fillKinds();
  fillPeriods();
  year.addEventListener("change", () => (fillKinds(), fillPeriods(), onChange(read())));
  kind.addEventListener("change", () => (fillPeriods(), onChange(read())));
  for (const el of [period, radius]) el.addEventListener("change", () => onChange(read()));
  return read();
}
