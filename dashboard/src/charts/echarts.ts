import * as echarts from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import { AriaComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";

echarts.use([BarChart, LineChart, AriaComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent, SVGRenderer]);

export { echarts };
export type { EChartsCoreOption as ChartOption } from "echarts/core";

export interface Colors {
  text: string;
  text2: string;
  muted: string;
  border: string;
  borderLight: string;
  raised: string;
  primary: string;
  success: string;
  failed: string;
  mixed: string;
  inconclusive: string;
  qualified: string;
  missing: string;
  notChecked: string;
  other: string;
  descriptive: string;
  uninformative: string;
  fontBody: string;
}

export function readColors(): Colors {
  const cs = getComputedStyle(document.documentElement);
  const v = (name: string) => cs.getPropertyValue(name).trim();
  return {
    text: v("--color-text"),
    text2: v("--color-text-secondary"),
    muted: v("--color-text-muted"),
    border: v("--color-border"),
    borderLight: v("--color-border-light"),
    raised: v("--color-surface-raised"),
    primary: v("--color-primary"),
    success: v("--color-chart-successful"),
    failed: v("--color-chart-failed"),
    mixed: v("--color-chart-mixed"),
    inconclusive: v("--color-chart-inconclusive"),
    qualified: v("--color-chart-qualified"),
    missing: v("--color-chart-missing"),
    notChecked: v("--color-chart-not-checked"),
    other: v("--color-chart-other"),
    descriptive: v("--color-chart-descriptive"),
    uninformative: v("--color-chart-uninformative"),
    fontBody: v("--font-body"),
  };
}

export const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

export function baseOption(c: Colors) {
  return {
    backgroundColor: "transparent",
    textStyle: { fontFamily: c.fontBody, color: c.text2, fontSize: 12 },
    aria: { enabled: false },
    animation: !reducedMotion(),
    animationDuration: 700,
    animationEasing: "cubicOut",
    animationDelay: (i: number) => i * 40,
    animationDurationUpdate: 450,
    animationEasingUpdate: "cubicInOut",
    animationDelayUpdate: 0,
    tooltip: {
      backgroundColor: c.raised,
      borderColor: c.border,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: c.text, fontFamily: c.fontBody, fontSize: 12 },
      extraCssText: "box-shadow: 0 4px 16px rgba(0,0,0,.12); border-radius: 8px;",
      confine: true,
    },
  };
}

export function axisStyle(c: Colors) {
  return {
    axisLine: { lineStyle: { color: c.border } },
    axisTick: { lineStyle: { color: c.border } },
    axisLabel: { color: c.muted, fontFamily: c.fontBody, fontSize: 11 },
    splitLine: { lineStyle: { color: c.borderLight } },
  };
}
