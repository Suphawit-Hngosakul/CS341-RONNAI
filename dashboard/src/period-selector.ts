// ตัวเลือก ปี / ช่วงเวลา / รัศมี บน header
import { periodLabel } from "./community-priority";
import type { Meta, Selection } from "./types";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

export function initSelectors(meta: Meta, onChange: (s: Selection) => void): Selection {
  const year = $<HTMLSelectElement>("sel-year");
  const period = $<HTMLSelectElement>("sel-period");
  const radius = $<HTMLSelectElement>("sel-radius");

  year.innerHTML = meta.years.map((y) => `<option value="${y}">${y} (พ.ศ. ${y + 543})</option>`).join("");
  year.value = String(meta.years[meta.years.length - 1]);

  const periods = [...meta.periods].sort((a, b) => (a === "ANNUAL" ? -1 : b === "ANNUAL" ? 1 : a.localeCompare(b)));
  period.innerHTML = periods.map((p) => `<option value="${p}">${periodLabel(p)}</option>`).join("");
  period.value = periods.includes("ANNUAL") ? "ANNUAL" : periods[0];

  radius.innerHTML = meta.radii.map((r) => `<option value="${r}">${r} ม.</option>`).join("");
  radius.value = String(meta.radii.includes(200) ? 200 : meta.radii[0]);

  const read = (): Selection => ({ year: Number(year.value), period: period.value, radius: Number(radius.value) });
  for (const el of [year, period, radius]) el.addEventListener("change", () => onChange(read()));
  return read();
}
