import type { Run } from "./api";
import { formatDateTime } from "./format";
import type { Answer, Tone } from "./components/Tone";

export const STEPS = [
  { id: "ingest", label: "Ingest", latest: "Latest preprints" },
  { id: "parse", label: "Parse", latest: "Latest parsed preprints" },
  { id: "enrich", label: "Enrich", latest: "Latest DOI matches" },
  { id: "check", label: "Check", latest: "Latest findings" },
  { id: "gate", label: "Gate", latest: "Latest gate decisions" },
  { id: "deliver", label: "Deliver", latest: "Latest notifications" },
] as const;

export type StepId = (typeof STEPS)[number]["id"];

export const GOOD_RATE = 95;
export const BAD_RATE = 80;

const pct = (rate: number) => `${Math.round(rate)}%`;
const share = (items: number, errors: number) => (items + errors === 0 ? null : (items / (items + errors)) * 100);

export const runRate = (run: Run) => share(run.items_processed, run.errors_count);

export interface StepTotals {
  runs: number;
  items: number;
  errors: number;
  rate: number | null;
}

export function stepTotals(runs: Run[]): StepTotals {
  const items = runs.reduce((a, r) => a + r.items_processed, 0);
  const errors = runs.reduce((a, r) => a + r.errors_count, 0);
  return { runs: runs.length, items, errors, rate: share(items, errors) };
}

export function rateBand(rate: number | null): Tone {
  if (rate === null) return "none";
  if (rate >= GOOD_RATE) return "good";
  return rate >= BAD_RATE ? "warn" : "bad";
}

export interface StepPoint {
  id: number;
  startedAt: string;
  items: number;
  errors: number;
  rate: number | null;
  stopReason: string | null;
}

export interface StepSeries {
  points: StepPoint[];
  startedAt: string[];
  rates: (number | null)[];
  items: number[];
  errors: number[];
  failed: boolean[];
}

export function stepSeries(runs: Run[]): StepSeries {
  const points = [...runs].reverse().map((r) => ({
    id: r.id,
    startedAt: r.started_at,
    items: r.items_processed,
    errors: r.errors_count,
    rate: runRate(r),
    stopReason: typeof r.meta.stop_reason === "string" ? r.meta.stop_reason : null,
  }));
  return {
    points,
    startedAt: points.map((p) => p.startedAt),
    rates: points.map((p) => p.rate),
    items: points.map((p) => p.items),
    errors: points.map((p) => p.errors),
    failed: points.map((p) => p.rate !== null && p.rate < BAD_RATE),
  };
}

export function stepSummary(label: string, runs: Run[]): string {
  const noun = runs.length === 1 ? "run" : "runs";
  if (runs.length === 0) return `No ${label.toLowerCase()} runs yet.`;
  const { rate } = stepTotals(runs);
  if (rate === null) return `${label} had nothing to process in the last ${runs.length} ${noun}.`;
  const lowest = stepSeries(runs).points.reduce<StepPoint | null>(
    (low, p) => (p.rate !== null && (low === null || p.rate < (low.rate as number)) ? p : low),
    null,
  );
  const tail = lowest ? `; the lowest run was ${pct(lowest.rate as number)} on ${formatDateTime(lowest.startedAt)}` : "";
  return `${label} succeeded on ${pct(rate)} of documents across the last ${runs.length} ${noun}${tail}.`;
}

const VERDICT: Record<Tone, string> = { good: "OK", warn: "Attention", bad: "Problem", none: "No data" };

export function stepsAnswer(runs: Run[]): Answer {
  const rated = STEPS.map((s) => ({ s, rate: stepTotals(runs.filter((r) => r.stage === s.id)).rate })).filter(
    (x): x is { s: (typeof STEPS)[number]; rate: number } => x.rate !== null,
  );
  if (rated.length === 0) return { tone: "none", verdict: VERDICT.none, text: "No step has processed documents yet." };
  const worst = rated.reduce((a, b) => (b.rate < a.rate ? b : a));
  const tone = rateBand(worst.rate);
  const text =
    tone === "good"
      ? `Every step succeeded on at least ${pct(worst.rate)} of documents.`
      : `${worst.s.label} is the weakest step at ${pct(worst.rate)} success.`;
  return { tone, verdict: VERDICT[tone], text };
}
