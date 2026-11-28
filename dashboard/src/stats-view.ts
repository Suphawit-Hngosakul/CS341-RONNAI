// แท็บ "จัดลำดับชุมชน": KPI, 10 อันดับ, scatter, ตาราง
import { FONT, chart } from "./charts";
import { TIER, fmt, pct, periodLabel } from "./community-priority";
import type { CommunityList, Tier } from "./types";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const mean = (xs: (number | null)[]) => {
  const v = xs.filter((x): x is number => typeof x === "number");
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
};

export function createStats(onOpen: (id: string) => void) {
  let data: CommunityList | null = null;

  for (const id of ["tbl-tier", "tbl-search"]) $(id).addEventListener("input", renderTable);
  $("rank-body").addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLElement>("[data-open]");
    if (b) onOpen(b.dataset.open!);
  });

  function renderTable() {
    if (!data) return;
    const tier = $<HTMLSelectElement>("tbl-tier").value as Tier | "all";
    const q = $<HTMLInputElement>("tbl-search").value.trim().toLowerCase();
    const rows = data.items.filter(
      (i) => (tier === "all" || i.tier === tier) && (!q || `${i.community_id} ${i.name ?? ""} ${i.district ?? ""}`.toLowerCase().includes(q)),
    );
    $("rank-body").innerHTML = rows
      .map(
        (i) => `<tr>
        <td><b>${i.priority_rank ?? "–"}</b></td>
        <td>${i.name ?? i.community_id}<br><small>${[i.community_id, i.district].filter(Boolean).join(" · ")}</small></td>
        <td><span class="v-pill ${i.tier}">${TIER[i.tier].short}</span> ${fmt(i.priority_score, 0)}</td>
        <td>${fmt(i.lst_mean, 1, "°C")}</td>
        <td>${fmt(i.ndvi_mean, 2)} <small>(${pct(i.green_ratio)})</small></td>
        <td>${fmt(i.builtup_pct, 0, "%")} <small>(${i.building_count ?? "—"} หลัง)</small></td>
        <td><button class="mini-btn" data-open="${i.community_id}">ดูบนแผนที่</button></td>
      </tr>`,
      )
      .join("");
  }

  return {
    render(d: CommunityList) {
      data = d;
      const it = d.items;
      const hi = it.filter((i) => i.tier === "high");
      const lo = it.filter((i) => i.tier === "low");
      const dLst = mean(hi.map((i) => i.lst_mean)) !== null && mean(lo.map((i) => i.lst_mean)) !== null ? mean(hi.map((i) => i.lst_mean))! - mean(lo.map((i) => i.lst_mean))! : null;
      $("headline").textContent = `จัดลำดับ ${d.count} ชุมชน · ${periodLabel(d.period)} ${d.year} · รัศมี ${d.radius_m} ม.`;
      $("kpis").innerHTML = `
        <div class="kpi" style="border-top-color:${TIER.high.color}"><div class="l">ชุมชนที่ควรแก้ไขก่อน</div><div class="v">${hi.length}</div><div class="l">คะแนน ≥ 67 จาก 100</div></div>
        <div class="kpi" style="border-top-color:#ef4444"><div class="l">กลุ่มเร่งด่วน ร้อนกว่ากลุ่มต่ำ</div><div class="v">${dLst === null ? "—" : `+${dLst.toFixed(1)}°C`}</div><div class="l">LST เฉลี่ย ${fmt(mean(hi.map((i) => i.lst_mean)), 1, "°C")} vs ${fmt(mean(lo.map((i) => i.lst_mean)), 1, "°C")}</div></div>
        <div class="kpi" style="border-top-color:#16a34a"><div class="l">พื้นที่สีเขียว (เร่งด่วน vs ต่ำ)</div><div class="v">${pct(mean(hi.map((i) => i.green_ratio)))} / ${pct(mean(lo.map((i) => i.green_ratio)))}</div><div class="l">สัดส่วนพิกเซล NDVI &gt; 0.3</div></div>
        <div class="kpi" style="border-top-color:#7c3aed"><div class="l">อาคาร (เร่งด่วน vs ต่ำ)</div><div class="v">${fmt(mean(hi.map((i) => i.builtup_pct)), 0, "%")} / ${fmt(mean(lo.map((i) => i.builtup_pct)), 0, "%")}</div><div class="l">สัดส่วนพื้นที่หลังคา</div></div>
        <div class="kpi" style="border-top-color:${TIER.nodata.color}"><div class="l">ข้อมูลไม่พอ (เมฆบัง)</div><div class="v">${d.tiers.nodata ?? 0}</div><div class="l">ไม่ถูกจัดอันดับในช่วงนี้</div></div>`;

      const top = it.filter((i) => i.priority_score !== null).slice(0, 10).reverse();
      const w = (k: "lst_pr" | "green_pr" | "dense_pr") => top.map((i) => +(((i[k] ?? 0) * 100) / 3).toFixed(1));
      chart($("c-top")).setOption(
        {
          textStyle: FONT,
          tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
          legend: { top: 0 },
          grid: { left: 110, right: 48, top: 30, bottom: 24 },
          xAxis: { type: "value", max: 100, name: "คะแนน" },
          yAxis: { type: "category", data: top.map((i) => i.name ?? i.community_id) },
          series: [
            { name: "ความร้อน (LST)", type: "bar", stack: "s", itemStyle: { color: "#ef4444" }, data: w("lst_pr") },
            { name: "ขาดพื้นที่เขียว", type: "bar", stack: "s", itemStyle: { color: "#a16207" }, data: w("green_pr") },
            { name: "อาคารหนาแน่น", type: "bar", stack: "s", itemStyle: { color: "#7c3aed" }, data: w("dense_pr") },
          ],
        },
        true,
      );

      const pts = it.filter((i) => i.lst_mean !== null && i.builtup_pct !== null);
      chart($("c-scatter")).setOption(
        {
          textStyle: FONT,
          tooltip: {
            formatter: (p: { data: [number, number, number, string, string] }) =>
              `<b>${p.data[3]}</b><br>อาคาร ${p.data[0].toFixed(0)}% · LST ${p.data[1].toFixed(1)}°C<br>NDVI ${p.data[2].toFixed(2)} · ${TIER[p.data[4] as Tier].short}`,
          },
          grid: { left: 48, right: 20, top: 34, bottom: 40 },
          xAxis: { type: "value", name: "อาคาร (% พื้นที่)", nameLocation: "middle", nameGap: 26, scale: true },
          yAxis: { type: "value", name: "LST (°C)", scale: true },
          series: [
            {
              type: "scatter",
              data: pts.map((i) => [i.builtup_pct, i.lst_mean, i.ndvi_mean ?? 0, i.name ?? i.community_id, i.tier]),
              symbolSize: (v: number[]) => 8 + Math.max(0, 0.5 - v[2]) * 40, // NDVI ยิ่งต่ำ จุดยิ่งใหญ่
              itemStyle: { color: (p: { data: string[] }) => TIER[p.data[4] as Tier].color, opacity: 0.8, borderColor: "#fff" },
            },
          ],
        },
        true,
      );
      renderTable();
    },
  };
}
