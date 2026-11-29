// แผงรายละเอียดด้านขวาเมื่อเลือก 1 ชุมชน
import { FONT, chart } from "./charts";
import { MONTHS_TH, TIER, actions, factors, fmt, pct, periodLabel } from "./community-priority";
import type { CommunityDetail } from "./types";

const $ = (id: string) => document.getElementById(id)!;

export function showLoading(id: string) {
  $("detail-drawer").classList.remove("hidden");
  $("drawer-title").textContent = id;
  $("drawer-sub").textContent = "กำลังโหลด…";
  $("drawer-body").innerHTML = `<p class="note">กำลังโหลดข้อมูลชุมชน…</p>`;
}

export function hide() {
  $("detail-drawer").classList.add("hidden");
}

export function renderDetail(d: CommunityDetail) {
  const c = d.community;
  const r = d.current;
  const tier = r?.tier ?? "nodata";
  const t = TIER[tier];

  $("detail-drawer").classList.remove("hidden");
  $("drawer-head").className = `drawer-head ${t.theme}`;
  $("drawer-badge").textContent = t.label;
  $("drawer-title").textContent = c.name ? `${c.name} (${c.community_id})` : `ชุมชน ${c.community_id}`;
  $("drawer-sub").textContent = [c.district, `รัศมี ${d.radius_m} ม.`, `${periodLabel(d.period)} ${d.year}`].filter(Boolean).join(" · ");

  if (!r) {
    $("drawer-body").innerHTML = `<p class="note">ไม่มีข้อมูลของช่วงเวลานี้</p>`;
    return;
  }

  const fs = factors(r);
  const acts = actions(r);
  const isMonth = (p: string) => /^\d{2}$/.test(p);
  const missing = d.series.filter((s) => isMonth(s.period) && s.lst_mean === null).map((s) => periodLabel(s.period));

  $("drawer-body").innerHTML = `
    <div class="prio-box tier-${tier}">
      <div class="prio-top">
        <div>
          <span class="prio-rank-badge">${r.priority_rank ? `อันดับ ${r.priority_rank} จาก ${r.n_ranked}` : "ไม่ได้จัดอันดับ"}</span>
          <div class="prio-tier-title">${t.label}</div>
        </div>
        <div class="prio-score-circle"><b>${fmt(r.priority_score, 0)}</b><span>/ 100</span></div>
      </div>
      ${fs.length ? `<div class="prio-reason"><b>เพราะ</b><ul>${fs.map((f) => `<li>${f.text}</li>`).join("")}</ul></div>` : `<div class="prio-reason">ข้อมูลไม่ครบ 3 ตัวแปร (มักเกิดจากเมฆบังภาพดาวเทียมในเดือนนี้) ลองเลือก "ทั้งปี"</div>`}
      ${acts.length ? `<div><div class="prio-sec-title">แนวทางที่ควรพิจารณา</div><div class="prio-actions-wrap">${acts
        .map((a, i) => `<div class="prio-step"><div class="prio-step-head"><span class="prio-num">ข้อ ${i + 1}</span><span class="prio-tag">${a.tag}</span></div><strong>${a.title}</strong><p>${a.text}</p></div>`)
        .join("")}</div></div>` : ""}
    </div>

    <div class="d-kpis">
      <div class="d-kpi warm"><div class="lbl">อุณหภูมิพื้นผิว LST</div><div class="val">${fmt(r.lst_mean, 1, "°C")}</div><div class="sub">P90 ${fmt(r.lst_p90, 1, "°C")} · ${r.lst_scenes ?? "—"} ภาพ</div></div>
      <div class="d-kpi cool"><div class="lbl">พืชพรรณ NDVI</div><div class="val">${fmt(r.ndvi_mean, 2)}</div><div class="sub">พื้นที่เขียว ${pct(r.green_ratio)}</div></div>
      <div class="d-kpi amber"><div class="lbl">ความหนาแน่นอาคาร</div><div class="val">${fmt(r.builtup_pct, 1, "%")}</div><div class="sub">${r.building_count ?? "—"} หลัง (Open Buildings)</div></div>
      <div class="d-kpi blue"><div class="lbl">อาคาร 3D ในโซน</div><div class="val">${c.ref_buildings ?? "—"} หลัง</div><div class="sub">เฉลี่ย ${fmt(c.avg_floors, 1)} ชั้น · สูงสุด ${fmt(c.max_height_m, 0, " ม.")}</div></div>
    </div>

    <div class="d-card">
      <h4>LST และ NDVI รายเดือน (รัศมี ${d.radius_m} ม.)</h4>
      <div class="d-chart" id="d-chart-month"></div>
      ${missing.length ? `<p class="note">ไม่มีค่า LST เดือน ${missing.join(", ")} (เมฆบัง / ภาพไม่ผ่านเกณฑ์)</p>` : ""}
    </div>

    <div class="d-card">
      <h4>เทียบตามรัศมีโซน (${periodLabel(d.period)})</h4>
      <table class="d-table">
        <thead><tr><th>รัศมี</th><th>LST</th><th>NDVI</th><th>อาคาร</th><th>คะแนน</th></tr></thead>
        <tbody>${d.by_radius
          .map(
            (b) => `<tr class="${b.radius_m === d.radius_m ? "cur" : ""}"><td>${b.radius_m} ม.</td><td>${fmt(b.lst_mean, 1, "°C")}</td><td>${fmt(b.ndvi_mean, 2)}</td><td>${fmt(b.builtup_pct, 0, "%")}</td><td><span class="dot" style="background:${TIER[b.tier].color}"></span>${fmt(b.priority_score, 0)}</td></tr>`,
          )
          .join("")}</tbody>
      </table>
    </div>`;

  const months = d.series.filter((s) => isMonth(s.period)); // กราฟรายเดือน (ไม่รวมฤดู/ทั้งปี)
  chart(document.getElementById("d-chart-month")!).setOption(
    {
      textStyle: FONT,
      grid: { left: 40, right: 44, top: 28, bottom: 24 },
      tooltip: { trigger: "axis" },
      legend: { top: 0, itemWidth: 14, textStyle: { fontSize: 11 } },
      xAxis: { type: "category", data: months.map((m) => MONTHS_TH[Number(m.period) - 1]), axisLabel: { fontSize: 10 } },
      yAxis: [
        { type: "value", name: "°C", scale: true, nameTextStyle: { fontSize: 10 }, axisLabel: { fontSize: 10 } },
        { type: "value", name: "NDVI", min: 0, max: 0.6, nameTextStyle: { fontSize: 10 }, axisLabel: { fontSize: 10 }, splitLine: { show: false } },
      ],
      series: [
        { name: "LST", type: "line", connectNulls: false, symbolSize: 6, itemStyle: { color: "#ef4444" }, data: months.map((m) => m.lst_mean) },
        { name: "NDVI", type: "bar", yAxisIndex: 1, barWidth: "45%", itemStyle: { color: "#86efac" }, data: months.map((m) => m.ndvi_mean) },
      ],
    },
    true,
  );
}
