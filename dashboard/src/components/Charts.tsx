import { useCallback, useMemo, type ReactNode } from "react";
import type { Activity, FindingCount, Run } from "../api";
import { activityOption, findingOption, providerOption, runOption, stageOption } from "../charts/options";
import {
  activitySeries,
  findingSeries,
  GROUPS,
  providerSeries,
  runSeries,
  stageSeries,
} from "../charts/series";
import { formatDateTime, formatDuration } from "../format";
import { Chart, type ChartClick } from "./Chart";
import { ChartCard } from "./ChartCard";

const sum = (values: number[]) => values.reduce((a, b) => a + b, 0);

export const CHART_HEIGHT = { stages: 320, activity: 280, runs: 280, findings: 260, providers: 300 };

export function Skeleton({ height }: { height: number }) {
  return <div className="skeleton" style={{ height }} aria-hidden="true" />;
}

export function StageChart({
  documents,
  onSelect,
}: {
  documents: Record<string, number>;
  onSelect: (status: string) => void;
}) {
  const points = useMemo(() => stageSeries(documents), [documents]);
  const build = useCallback((c: Parameters<typeof stageOption>[1]) => stageOption(points, c), [points]);
  const click = useCallback(
    (e: ChartClick) => {
      const status = (e.data as { status?: string } | undefined)?.status;
      if (status) onSelect(status);
    },
    [onSelect],
  );
  const total = sum(points.map((p) => p.value));
  const summary = `${total} documents in total. Select a bar to list its documents.`;
  return (
    <ChartCard
      title="Documents by status"
      summary={summary}
      minHeight={CHART_HEIGHT.stages}
      table={{
        caption: "Documents by status",
        columns: ["Status", "Group", "Documents"],
        rows: points.map((p) => [
          <button key={p.status} type="button" className="cell-btn" onClick={() => onSelect(p.status)}>
            {p.label}
          </button>,
          GROUPS.find((g) => g.key === p.group)?.label,
          p.value,
        ]),
      }}
    >
      <Chart build={build} height={CHART_HEIGHT.stages} label={summary} onClick={click} />
    </ChartCard>
  );
}

export function ActivityChart({ activity }: { activity: Activity }) {
  const series = useMemo(() => activitySeries(activity.days), [activity.days]);
  const build = useCallback((c: Parameters<typeof activityOption>[1]) => activityOption(series, c), [series]);
  const totals = series.dates.map((_, i) => sum(series.series.map((s) => s.data[i])));
  const total = sum(totals);
  const busiest = totals.indexOf(Math.max(...totals, 0));
  const days = activity.days.length;
  const summary =
    total === 0
      ? `No documents were ingested in the last ${days} days.`
      : `${total} documents ingested in the last ${days} days; the busiest day was ${series.dates[busiest]} with ${totals[busiest]}.`;
  return (
    <ChartCard
      title={`Documents ingested per day (last ${days} days)`}
      summary={summary}
      minHeight={CHART_HEIGHT.activity}
      table={{
        caption: "Documents ingested per day by status group",
        columns: ["Date", ...series.series.map((s) => s.label), "Total"],
        rows: series.dates.map((date, i) => [date, ...series.series.map((s) => s.data[i]), totals[i]]),
      }}
    >
      <Chart build={build} height={CHART_HEIGHT.activity} label={summary} />
    </ChartCard>
  );
}

export function RunChart({ runs, details }: { runs: Run[]; details: ReactNode }) {
  const series = useMemo(() => runSeries(runs), [runs]);
  const build = useCallback((c: Parameters<typeof runOption>[1]) => runOption(series, c), [series]);
  const errored = series.points.filter((p) => p.failed).length;
  const summary = `The last ${series.points.length} runs processed ${sum(series.points.map((p) => p.items))} items; ${
    errored === 0 ? "none had errors" : `${errored} had errors and are drawn in red`
  }.`;
  return (
    <>
      <ChartCard
        title="Items processed per run"
        summary={summary}
        minHeight={CHART_HEIGHT.runs}
        table={{
          caption: "Items processed per run, oldest first",
          columns: ["Stage", "Started", "Duration", "Items", "Errors"],
          rows: series.points.map((p) => [
            p.stage,
            formatDateTime(p.startedAt),
            formatDuration(p.durationSeconds),
            p.items,
            p.errors,
          ]),
        }}
      >
        <Chart build={build} height={CHART_HEIGHT.runs} label={summary} />
      </ChartCard>
      <details className="all-runs">
        <summary>All runs</summary>
        {details}
      </details>
    </>
  );
}

export function FindingChart({ findings }: { findings: FindingCount[] }) {
  const series = useMemo(() => findingSeries(findings), [findings]);
  const build = useCallback((c: Parameters<typeof findingOption>[1]) => findingOption(series, c), [series]);
  if (findings.length === 0) return <div className="card empty">No findings yet.</div>;
  const total = sum(findings.map((f) => f.count));
  const summary = `${total} findings across ${series.modules.length} checks.`;
  return (
    <ChartCard
      title="Findings by check and outcome"
      summary={summary}
      minHeight={CHART_HEIGHT.findings}
      table={{
        caption: "Findings by check module and gate status",
        columns: ["Check", ...series.series.map((s) => s.label)],
        rows: series.modules.map((m, i) => [m, ...series.series.map((s) => s.data[i])]),
      }}
    >
      <Chart build={build} height={CHART_HEIGHT.findings} label={summary} />
    </ChartCard>
  );
}

export function ProviderChart({ providers }: { providers: Record<string, number> }) {
  const top = useMemo(() => providerSeries(providers), [providers]);
  const build = useCallback((c: Parameters<typeof providerOption>[1]) => providerOption(top, c), [top]);
  if (top.length === 0) return <div className="card empty">No preprints yet.</div>;
  const total = sum(Object.values(providers));
  const summary = `${top[0].name} supplies the most preprints: ${top[0].value} of ${total}.`;
  return (
    <ChartCard
      title="Where preprints come from"
      summary={summary}
      minHeight={CHART_HEIGHT.providers}
      table={{
        caption: "Preprints by provider, ten largest",
        columns: ["Provider", "Preprints"],
        rows: top.map((p) => [p.name, p.value]),
      }}
    >
      <Chart build={build} height={CHART_HEIGHT.providers} label={summary} />
    </ChartCard>
  );
}
