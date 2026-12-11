import type { ActivityDay, FindingCount, Run } from "../api";
import { OFF_PATH_STATUSES, PATH_STATUSES, statusLabel } from "../statuses";

export type GroupKey = "waiting" | "progress" | "gated" | "notified" | "skipped" | "problem";

export const GROUPS: { key: GroupKey; label: string }[] = [
  { key: "waiting", label: "Waiting" },
  { key: "progress", label: "In progress" },
  { key: "gated", label: "Gated" },
  { key: "notified", label: "Notified" },
  { key: "skipped", label: "Skipped or unsupported" },
  { key: "problem", label: "Delivery problems" },
];

const GROUP_OF: Record<string, GroupKey> = {
  ingested: "waiting",
  gated: "gated",
  notified: "notified",
  skipped: "skipped",
  unsupported: "skipped",
  delivery_failed: "problem",
};

export const statusGroup = (status: string): GroupKey => GROUP_OF[status] ?? "progress";

export interface StagePoint {
  status: string;
  label: string;
  value: number;
  group: GroupKey;
}

export function stageSeries(documents: Record<string, number>): StagePoint[] {
  return [...PATH_STATUSES, ...OFF_PATH_STATUSES].map((status) => ({
    status,
    label: statusLabel(status),
    value: documents[status] ?? 0,
    group: statusGroup(status),
  }));
}

export interface ActivitySeries {
  dates: string[];
  series: { group: GroupKey; label: string; data: number[] }[];
}

export function activitySeries(days: ActivityDay[]): ActivitySeries {
  const series = GROUPS.map(({ key, label }) => ({
    group: key,
    label,
    data: days.map((day) =>
      Object.entries(day.statuses).reduce((sum, [status, n]) => (statusGroup(status) === key ? sum + n : sum), 0),
    ),
  })).filter((s) => s.data.some((n) => n > 0));
  return { dates: days.map((d) => d.date), series };
}

export interface RunPoint {
  id: number;
  stage: string;
  items: number;
  errors: number;
  failed: boolean;
  startedAt: string;
  durationSeconds: number | null;
  stopReason: string | null;
}

export function runSeries(runs: Run[]): { stages: string[]; points: RunPoint[] } {
  const points = [...runs].reverse().map((r) => ({
    id: r.id,
    stage: r.stage,
    items: r.items_processed,
    errors: r.errors_count,
    failed: r.errors_count > 0,
    startedAt: r.started_at,
    durationSeconds: r.duration_seconds,
    stopReason: typeof r.meta.stop_reason === "string" ? r.meta.stop_reason : null,
  }));
  return { stages: [...new Set(points.map((p) => p.stage))], points };
}

const GATE_ORDER = ["auto_pass", "approved", "pending_review", "rejected", "expired"];

export interface FindingSeries {
  modules: string[];
  series: { gate: string; label: string; data: number[] }[];
}

export function findingSeries(findings: FindingCount[]): FindingSeries {
  const modules = [...new Set(findings.map((f) => f.check_module))].sort();
  const seen = new Set(findings.map((f) => f.gate_status));
  const known = GATE_ORDER.filter((g) => seen.has(g));
  const other = [...seen].filter((g) => !GATE_ORDER.includes(g)).sort();
  const series = [...known, ...other].map((gate) => ({
    gate,
    label: statusLabel(gate),
    data: modules.map(
      (m) => findings.find((f) => f.check_module === m && f.gate_status === gate)?.count ?? 0,
    ),
  }));
  return { modules, series };
}

export function providerSeries(providers: Record<string, number>, top = 10) {
  return Object.entries(providers)
    .sort((a, b) => b[1] - a[1])
    .slice(0, top)
    .map(([name, value]) => ({ name, value }));
}
