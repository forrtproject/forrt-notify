import { useCallback, useMemo, useState } from "react";
import { getRuns } from "../api";
import { stepOption } from "../charts/options";
import { formatDateTime } from "../format";
import { rateBand, STEPS, stepSeries, stepSummary, stepTotals, type StepId } from "../steps";
import { usePoll } from "../usePoll";
import { Chart } from "./Chart";
import { ChartCard } from "./ChartCard";
import { Skeleton } from "./Charts";
import { Signals, type Signal } from "./Signals";
import { StepItems } from "./StepItems";
import { toneWord } from "./Tone";

const RUN_LIMIT = 50;
const STEP_CHART_HEIGHT = 280;
const SIGNAL_HEIGHT = 100;

const pct = (rate: number | null) => (rate === null ? "–" : `${Math.round(rate)}%`);

function StepPanel({ step }: { step: StepId }) {
  const { label, latest } = STEPS.find((s) => s.id === step)!;
  const runs = usePoll(useCallback(() => getRuns(RUN_LIMIT, step), [step])).data;
  const series = useMemo(() => (runs ? stepSeries(runs) : null), [runs]);
  const build = useCallback(
    (c: Parameters<typeof stepOption>[1]) => stepOption(series ?? stepSeries([]), c),
    [series],
  );

  if (!runs || !series) {
    return (
      <>
        <ul className="signals steps-kpis" aria-hidden="true">
          {Array.from({ length: 4 }, (_, i) => (
            <li key={i}><Skeleton height={SIGNAL_HEIGHT} /></li>
          ))}
        </ul>
        <Skeleton height={STEP_CHART_HEIGHT + 110} />
        <Skeleton height={520} />
      </>
    );
  }

  const totals = stepTotals(runs);
  const band = rateBand(totals.rate);
  const kpis: Signal[] = [
    { key: "runs", label: "Runs", value: totals.runs, tone: "none", hint: `Recent ${label.toLowerCase()} runs` },
    { key: "items", label: "Processed", value: totals.items, tone: "none", hint: "Documents handled" },
    { key: "errors", label: "Errors", value: totals.errors, tone: totals.errors > 0 ? "bad" : "none", hint: "Documents that failed" },
    { key: "rate", label: "Success rate", value: pct(totals.rate), tone: band, hint: `${toneWord(band)} overall` },
  ];
  const summary = stepSummary(label, runs);

  return (
    <>
      <Signals signals={kpis} selected={null} onSelect={() => {}} />
      <ChartCard
        title="Success rate per run"
        summary={summary}
        minHeight={STEP_CHART_HEIGHT}
        table={{
          caption: `${label} success rate per run, oldest first`,
          columns: ["Started", "Items", "Errors", "Success rate"],
          rows: series.points.map((p) => [formatDateTime(p.startedAt), p.items, p.errors, pct(p.rate)]),
        }}
      >
        <Chart build={build} height={STEP_CHART_HEIGHT} label={summary} />
      </ChartCard>
      <StepItems step={step} title={latest} />
    </>
  );
}

export function Steps() {
  const [step, setStep] = useState<StepId>("parse");
  return (
    <>
      <div className="seg" role="group" aria-label="Pipeline step">
        {STEPS.map((s) => (
          <button key={s.id} type="button" aria-pressed={step === s.id} onClick={() => setStep(s.id)}>
            {s.label}
          </button>
        ))}
      </div>
      <StepPanel key={step} step={step} />
    </>
  );
}
