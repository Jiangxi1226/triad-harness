import * as echarts from "echarts";
import { FONT_SANS, PALETTE, paletteOf, type Palette, type ThemeMode } from "../theme/tokens";

export type ChartTheme = `platform-${ThemeMode}`;

/** 给 ECharts 注册与界面一致的明暗主题；组件用 theme 属性选用。 */
export function registerChartTheme(mode: ThemeMode): ChartTheme {
  const p = PALETTE[mode];
  const axis = {
    axisLine: { lineStyle: { color: p.line2 } },
    axisTick: { show: false },
    axisLabel: { color: p.text2, fontSize: 11 },
    splitLine: { lineStyle: { color: p.line1 } },
  };
  echarts.registerTheme(`platform-${mode}`, {
    color: p.chart,
    backgroundColor: "transparent",
    textStyle: { fontFamily: FONT_SANS, color: p.text1 },
    legend: { textStyle: { color: p.text2, fontSize: 12 }, inactiveColor: p.text3, icon: "roundRect", itemWidth: 10, itemHeight: 10 },
    tooltip: {
      backgroundColor: p.bgMenu,
      borderColor: p.line2,
      textStyle: { color: p.text1, fontSize: 12 },
      extraCssText: `border-radius:10px;box-shadow:${p.shadow2};padding:8px 12px;`,
    },
    categoryAxis: axis,
    valueAxis: axis,
    line: { smooth: true, symbolSize: 6, lineWidth: 2, symbol: "circle" },
    bar: { itemStyle: { borderRadius: [6, 6, 0, 0] } },
    pie: { itemStyle: { borderColor: p.bg3, borderWidth: 2 } },
  });
  return `platform-${mode}`;
}

/** 运行状态的分组与颜色。ECharts 画在 canvas 上，不认识 CSS 变量，这里取色板里的实际值。 */
export function statusGroups(p: Palette): Record<string, { name: string; color: string }> {
  return {
    done: { name: "已完成", color: p.success },
    error: { name: "失败", color: p.error },
    rejected: { name: "失败", color: p.error },
    expired: { name: "失败", color: p.error },
    cancelled: { name: "已取消", color: p.text3 },
    waiting_approval: { name: "等待确认", color: p.warning },
    running: { name: "进行中", color: p.accent },
    queued: { name: "进行中", color: p.accent },
    paused: { name: "进行中", color: p.accent },
  };
}

export function usePalette(mode: ThemeMode): Palette {
  return paletteOf(mode);
}
