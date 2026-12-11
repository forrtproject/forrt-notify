import { formatDateTime, formatDuration } from "../format";
import { GOOD_RATE, type StepSeries } from "../steps";
import { axisStyle, baseOption, type Colors } from "./echarts";
import {
  type ActivitySeries,
  type FindingSeries,
  type GroupKey,
  type RunPoint,
  type StagePoint,
} from "./series";

export function groupColor(c: Colors, group: GroupKey): string {
  const map: Record<GroupKey, string> = {
    waiting: c.notChecked,
    progress: c.inconclusive,
    gated: c.qualified,
    notified: c.success,
    skipped: c.missing,
    problem: c.failed,
  };
  return map[group];
}

const GATE_COLOR = (c: Colors, gate: string) => {
  if (gate === "auto_pass" || gate === "approved") return c.success;
  if (gate === "pending_review") return c.mixed;
  if (gate === "rejected" || gate === "expired") return c.missing;
  return c.other;
};

const escape = (s: string) => s.replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`);

const legend = (c: Colors) => ({
  top: 0,
  icon: "roundRect",
  itemWidth: 10,
  itemHeight: 10,
  textStyle: { color: c.text2, fontSize: 12 },
});

const horizontalBars = (c: Colors) => ({
  xAxis: { type: "value", minInterval: 1, ...axisStyle(c) },
  yAxis: { type: "category", inverse: true, ...axisStyle(c), splitLine: { show: false } },
});

export function stageOption(points: StagePoint[], c: Colors) {
  return {
    ...baseOption(c),
    grid: { left: 130, right: 36, top: 8, bottom: 24 },
    ...horizontalBars(c),
    yAxis: { ...horizontalBars(c).yAxis, data: points.map((p) => p.label) },
    tooltip: { ...baseOption(c).tooltip, trigger: "item" },
    series: [
      {
        type: "bar",
        barMaxWidth: 22,
        label: { show: true, position: "right", color: c.text2, fontSize: 11 },
        data: points.map((p) => ({
          value: p.value,
          status: p.status,
          itemStyle: { color: groupColor(c, p.group), borderRadius: [0, 3, 3, 0] },
        })),
      },
    ],
  };
}

export function activityOption({ dates, series }: ActivitySeries, c: Colors) {
  return {
    ...baseOption(c),
    grid: { left: 40, right: 12, top: 36, bottom: 28 },
    legend: { ...legend(c), data: series.map((s) => s.label) },
    tooltip: { ...baseOption(c).tooltip, trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: {
      type: "category",
      data: dates,
      ...axisStyle(c),
      axisLabel: { ...axisStyle(c).axisLabel, formatter: (d: string) => d.slice(5) },
      splitLine: { show: false },
    },
    yAxis: { type: "value", minInterval: 1, ...axisStyle(c) },
    series: series.map((s, i) => ({
      name: s.label,
      type: "bar",
      stack: "ingested",
      barMaxWidth: 18,
      itemStyle: { color: groupColor(c, s.group), borderRadius: i === series.length - 1 ? [3, 3, 0, 0] : 0 },
      data: s.data,
    })),
  };
}

export function runOption({ stages, points }: { stages: string[]; points: RunPoint[] }, c: Colors) {
  const palette = [c.primary, c.qualified, c.descriptive, c.mixed, c.uninformative, c.other];
  const tooltip = (p: RunPoint) => {
    const rows = [
      ["Stage", p.stage],
      ["Started", formatDateTime(p.startedAt)],
      ["Duration", formatDuration(p.durationSeconds)],
      ["Items", String(p.items)],
      ["Errors", String(p.errors)],
      ...(p.stopReason ? [["Stopped", p.stopReason.replace(/_/g, " ")]] : []),
    ];
    return rows.map(([k, v]) => `<b>${k}</b> ${escape(v)}`).join("<br/>");
  };
  return {
    ...baseOption(c),
    grid: { left: 40, right: 12, top: 36, bottom: 12 },
    legend: { ...legend(c), data: stages },
    tooltip: {
      ...baseOption(c).tooltip,
      trigger: "item",
      formatter: (params: { dataIndex: number }) => tooltip(points[params.dataIndex]),
    },
    xAxis: {
      type: "category",
      data: points.map((p) => String(p.id)),
      ...axisStyle(c),
      axisLabel: { show: false },
      axisTick: { show: false },
      splitLine: { show: false },
    },
    yAxis: { type: "value", minInterval: 1, ...axisStyle(c) },
    series: stages.map((stage, i) => ({
      name: stage,
      type: "bar",
      stack: "runs",
      barMaxWidth: 16,
      itemStyle: { color: palette[i % palette.length], borderRadius: [3, 3, 0, 0] },
      data: points.map((p) =>
        p.stage === stage ? { value: p.items, itemStyle: p.failed ? { color: c.failed } : undefined } : null,
      ),
    })),
  };
}

export function findingOption({ modules, series }: FindingSeries, c: Colors) {
  return {
    ...baseOption(c),
    grid: { left: 110, right: 16, top: 36, bottom: 24 },
    legend: { ...legend(c), data: series.map((s) => s.label) },
    tooltip: { ...baseOption(c).tooltip, trigger: "axis", axisPointer: { type: "shadow" } },
    ...horizontalBars(c),
    yAxis: { ...horizontalBars(c).yAxis, data: modules },
    series: series.map((s) => ({
      name: s.label,
      type: "bar",
      stack: "findings",
      barMaxWidth: 22,
      itemStyle: { color: GATE_COLOR(c, s.gate) },
      data: s.data,
    })),
  };
}

export function providerOption(providers: { name: string; value: number }[], c: Colors) {
  return {
    ...baseOption(c),
    grid: { left: 110, right: 36, top: 8, bottom: 24 },
    ...horizontalBars(c),
    yAxis: { ...horizontalBars(c).yAxis, data: providers.map((p) => p.name) },
    tooltip: { ...baseOption(c).tooltip, trigger: "item" },
    series: [
      {
        type: "bar",
        barMaxWidth: 20,
        label: { show: true, position: "right", color: c.text2, fontSize: 11 },
        itemStyle: { color: c.primary, borderRadius: [0, 3, 3, 0] },
        data: providers.map((p) => p.value),
      },
    ],
  };
}

export function stepOption({ points, startedAt, rates, items, failed }: StepSeries, c: Colors) {
  const tooltip = (p: (typeof points)[number]) =>
    [
      ["Started", formatDateTime(p.startedAt)],
      ["Items", String(p.items)],
      ["Errors", String(p.errors)],
      ["Success rate", p.rate === null ? "Nothing to process" : `${Math.round(p.rate)}%`],
      ...(p.stopReason ? [["Stopped", p.stopReason.replace(/_/g, " ")]] : []),
    ]
      .map(([k, v]) => `<b>${k}</b> ${escape(v)}`)
      .join("<br/>");
  return {
    ...baseOption(c),
    grid: { left: 44, right: 44, top: 16, bottom: 28 },
    tooltip: {
      ...baseOption(c).tooltip,
      trigger: "axis",
      axisPointer: { type: "line" },
      formatter: (params: { dataIndex: number }[]) => tooltip(points[params[0].dataIndex]),
    },
    xAxis: {
      type: "category",
      data: startedAt.map((t) => formatDateTime(t)),
      ...axisStyle(c),
      axisLabel: { ...axisStyle(c).axisLabel, hideOverlap: true },
      splitLine: { show: false },
    },
    yAxis: [
      {
        type: "value",
        min: 0,
        max: 100,
        interval: 25,
        ...axisStyle(c),
        axisLabel: { ...axisStyle(c).axisLabel, formatter: "{value}%" },
      },
      { type: "value", minInterval: 1, ...axisStyle(c), splitLine: { show: false } },
    ],
    series: [
      {
        name: "Items processed",
        type: "bar",
        yAxisIndex: 1,
        z: 1,
        barMaxWidth: 16,
        itemStyle: { color: c.borderLight },
        data: items,
      },
      {
        name: "Success rate",
        type: "line",
        z: 3,
        connectNulls: false,
        symbolSize: 7,
        lineStyle: { color: c.success, width: 2 },
        itemStyle: { color: c.success },
        areaStyle: { color: c.success, opacity: 0.12 },
        data: rates.map((rate, i) => ({
          value: rate,
          ...(failed[i] ? { itemStyle: { color: c.failed }, symbolSize: 10 } : {}),
        })),
        markLine: {
          silent: true,
          symbol: "none",
          label: { show: false },
          lineStyle: { type: "dashed", color: c.muted },
          data: [{ yAxis: GOOD_RATE }],
        },
      },
    ],
  };
}
