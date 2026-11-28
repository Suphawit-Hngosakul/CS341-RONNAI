// ECharts แบบ tree-shaken (โหลดเฉพาะชนิดกราฟที่ใช้)
import * as echarts from "echarts/core";
import { BarChart, LineChart, ScatterChart } from "echarts/charts";
import { DatasetComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([BarChart, LineChart, ScatterChart, GridComponent, TooltipComponent, LegendComponent, DatasetComponent, MarkLineComponent, CanvasRenderer]);

const instances = new Map<HTMLElement, echarts.ECharts>();

export function chart(el: HTMLElement): echarts.ECharts {
  let c = instances.get(el);
  if (!c || c.isDisposed()) {
    c = echarts.init(el, undefined, { renderer: "canvas" });
    instances.set(el, c);
  }
  return c;
}

export function resizeAll() {
  for (const c of instances.values()) if (!c.isDisposed()) c.resize();
}

window.addEventListener("resize", resizeAll);

export const FONT = { fontFamily: "Sarabun, 'Noto Sans Thai', system-ui, sans-serif" };
