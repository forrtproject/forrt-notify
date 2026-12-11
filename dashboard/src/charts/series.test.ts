import type { ActivityDay, FindingCount, Run } from "../api";
import { activitySeries, findingSeries, providerSeries, runSeries, stageSeries, statusGroup } from "./series";

test("statusGroup places every status in one group", () => {
  expect(["ingested", "parsed", "gated", "notified", "unsupported", "delivering", "delivery_failed", "odd"].map(statusGroup)).toEqual([
    "waiting",
    "progress",
    "gated",
    "notified",
    "skipped",
    "progress",
    "problem",
    "progress",
  ]);
});

test("stageSeries follows path order then off-path and fills missing statuses with zero", () => {
  const points = stageSeries({ notified: 2, ingested: 5, delivery_failed: 1 });
  expect(points.map((p) => [p.status, p.value, p.group])).toEqual([
    ["ingested", 5, "waiting"],
    ["parsed", 0, "progress"],
    ["enriched", 0, "progress"],
    ["checked", 0, "progress"],
    ["gated", 0, "gated"],
    ["notified", 2, "notified"],
    ["skipped", 0, "skipped"],
    ["unsupported", 0, "skipped"],
    ["delivering", 0, "progress"],
    ["delivery_failed", 1, "problem"],
  ]);
  expect(points[0].label).toBe("Ingested");
});

test("activitySeries stacks by group, skips empty groups and keeps every day", () => {
  const days: ActivityDay[] = [
    { date: "2026-12-08", statuses: { ingested: 2, parsed: 1, enriched: 1 } },
    { date: "2026-12-09", statuses: {} },
    { date: "2026-12-10", statuses: { notified: 3, ingested: 1 } },
  ];
  expect(activitySeries(days)).toEqual({
    dates: ["2026-12-08", "2026-12-09", "2026-12-10"],
    series: [
      { group: "waiting", label: "Waiting", data: [2, 0, 1] },
      { group: "progress", label: "In progress", data: [2, 0, 0] },
      { group: "notified", label: "Notified", data: [0, 0, 3] },
    ],
  });
});

const run = (id: number, stage: string, items: number, errors: number, extra: Partial<Run> = {}): Run => ({
  id,
  stage,
  source: null,
  started_at: `2026-12-10T0${id}:00:00Z`,
  finished_at: null,
  duration_seconds: 5,
  items_processed: items,
  errors_count: errors,
  stopped_early: null,
  meta: {},
  ...extra,
});

test("runSeries reverses newest-first runs and lists stages in order of appearance", () => {
  const out = runSeries([
    run(3, "parse", 7, 1, { stopped_early: true, meta: { stop_reason: "budget" } }),
    run(2, "ingest", 4, 0),
    run(1, "parse", 2, 0),
  ]);
  expect(out.stages).toEqual(["parse", "ingest"]);
  expect(out.points.map((p) => [p.id, p.stage, p.items, p.errors, p.failed, p.stopReason])).toEqual([
    [1, "parse", 2, 0, false, null],
    [2, "ingest", 4, 0, false, null],
    [3, "parse", 7, 1, true, "budget"],
  ]);
});

test("findingSeries stacks gate statuses per module in a fixed gate order", () => {
  const findings: FindingCount[] = [
    { check_module: "flora", gate_status: "pending_review", count: 2 },
    { check_module: "flora", gate_status: "auto_pass", count: 5 },
    { check_module: "retraction", gate_status: "rejected", count: 1 },
    { check_module: "retraction", gate_status: "auto_pass", count: 3 },
  ];
  expect(findingSeries(findings)).toEqual({
    modules: ["flora", "retraction"],
    series: [
      { gate: "auto_pass", label: "Auto pass", data: [5, 3] },
      { gate: "pending_review", label: "Pending review", data: [2, 0] },
      { gate: "rejected", label: "Rejected", data: [0, 1] },
    ],
  });
});

test("providerSeries keeps the ten largest", () => {
  const providers = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`p${i}`, 12 - i]));
  const out = providerSeries(providers);
  expect(out).toHaveLength(10);
  expect(out[0]).toEqual({ name: "p0", value: 12 });
  expect(out[9]).toEqual({ name: "p9", value: 3 });
});
