// รายชื่อชุมชนในแผงซ้าย (ค้นหา + กรองระดับ) คลิกแล้วเลือกบนแผนที่
import { TIER, fmt } from "./community-priority";
import type { CommunityItem, Tier } from "./types";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

export function createList(onSelect: (id: string) => void) {
  let items: CommunityItem[] = [];
  let selected: string | null = null;
  let tierFilter: Tier | "all" = "all";
  const search = $<HTMLInputElement>("comm-search");
  const box = $("comm-list");

  search.addEventListener("input", render);
  $("tier-chips").addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLButtonElement>("button[data-tier]");
    if (!b) return;
    tierFilter = b.dataset.tier as Tier | "all";
    for (const x of $("tier-chips").querySelectorAll("button")) x.classList.toggle("active", x === b);
    render();
  });
  box.addEventListener("click", (e) => {
    const li = (e.target as HTMLElement).closest<HTMLElement>("[data-id]");
    if (li) onSelect(li.dataset.id!);
  });

  function render() {
    const q = search.value.trim().toLowerCase();
    const shown = items.filter(
      (i) =>
        (tierFilter === "all" || i.tier === tierFilter) &&
        (!q || i.community_id.toLowerCase().includes(q) || (i.name ?? "").toLowerCase().includes(q) || (i.district ?? "").toLowerCase().includes(q)),
    );
    $("comm-count").textContent = `${shown.length} / ${items.length} ชุมชน`;
    box.innerHTML = shown.length
      ? shown
          .map(
            (i) => `<li data-id="${i.community_id}" class="comm-item ${i.community_id === selected ? "active" : ""}">
          <span class="rank" style="background:${TIER[i.tier].color}">${i.priority_rank ?? "–"}</span>
          <div class="ci-main">
            <div class="ci-name">${i.name ? `${i.name} <small>${i.community_id}</small>` : i.community_id}</div>
            <div class="ci-meta">LST ${fmt(i.lst_mean, 1, "°")} · NDVI ${fmt(i.ndvi_mean, 2)} · อาคาร ${fmt(i.builtup_pct, 0, "%")}</div>
            <div class="ci-bar"><span style="width:${i.priority_score ?? 0}%;background:${TIER[i.tier].color}"></span></div>
          </div>
          <b class="ci-score">${fmt(i.priority_score, 0)}</b>
        </li>`,
          )
          .join("")
      : `<li class="note">ไม่พบชุมชนที่ตรงเงื่อนไข</li>`;
  }

  return {
    setItems(list: CommunityItem[]) {
      items = list;
      render();
    },
    select(id: string | null) {
      selected = id;
      render();
      box.querySelector(".comm-item.active")?.scrollIntoView({ block: "nearest" });
    },
  };
}
