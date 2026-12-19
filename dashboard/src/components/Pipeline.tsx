import { useEffect, useState } from "react";
import type { LastRun, Summary } from "../api";
import { formatRelative } from "../format";
import { STAGES, stageLabel, type Counts } from "../statuses";
import { stepLabel } from "./NowRunning";
import { Tile } from "./Tile";
import { ToneIcon } from "./Tone";

function RunLine({ run, now }: { run: LastRun | undefined; now: Date }) {
  if (!run) {
    return <p className="stage-run muted"><ToneIcon tone="none" size={16} /><span>Not run yet</span></p>;
  }
  const attention = run.stopped_early || run.errors_count > 0;
  const line = `Last run ${formatRelative(run.finished_at, now)} · ${run.items_processed} done`;
  if (!attention) {
    return <p className="stage-run"><ToneIcon tone="good" size={16} /><span>{line}</span></p>;
  }
  const title = run.title ?? (run.stopped_early ? "Stopped early" : "Finished with errors");
  const hint = run.hint ?? (run.title || run.stopped_early ? null : "See Problems.");
  return (
    <div className="stage-run-warn">
      <p className="stage-run"><ToneIcon tone="warn" size={16} /><span>{line}</span></p>
      <p className="stage-run-title">{title}</p>
      {hint && <p className="hint-line">{hint}</p>}
      {(run.detail || run.stop_reason) && (
        <details className="problem-detail">
          <summary>Technical detail</summary>
          <dl>
            {run.stop_reason && (
              <>
                <dt>Reason</dt>
                <dd className="mono">{run.stop_reason}</dd>
              </>
            )}
            {run.detail && (
              <>
                <dt>Message</dt>
                <dd className="mono">{run.detail}</dd>
              </>
            )}
          </dl>
        </details>
      )}
    </div>
  );
}

interface Props {
  summary: Summary;
  counts: Counts;
  selected: string;
  onSelect: (status: string) => void;
}

export function Pipeline({ summary, counts, selected, onSelect }: Props) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 15_000);
    return () => clearInterval(id);
  }, []);
  const runs = new Map((summary.last_runs ?? []).map((r) => [r.stage, r]));
  const running = summary.running ?? null;

  return (
    <section className="block" aria-labelledby="pipeline-h">
      <div>
        <h2 className="block-h" id="pipeline-h">Pipeline</h2>
        <p className="hint-line">Each stage takes papers from its queue. Select a queue to see its papers.</p>
      </div>
      <ol className="pipeline">
        {STAGES.map(({ stage, description, queue }, index) => {
          const name = stageLabel(stage);
          const live = running?.stage === stage ? running : null;
          const problems = summary.problems[stage] ?? 0;
          const hasCount = live !== null && live.position !== null && live.total !== null && live.total > 0;
          return (
            <li key={stage} className={`stage${live ? " is-running" : ""}`} aria-current={live ? "step" : undefined}>
              <h3 className="stage-name"><span className="stage-step" aria-hidden="true">{index + 1}</span>{name}</h3>
              <p className="hint-line">{description}</p>
              {queue ? (
                <Tile
                  label="Queue"
                  count={counts.of(queue)}
                  ariaLabel={`${name} queue, ${counts.of(queue)} ${counts.of(queue) === 1 ? "paper" : "papers"}`}
                  pressed={selected === queue}
                  onSelect={() => onSelect(queue)}
                />
              ) : (
                <p className="stage-source muted">Sources: OSF, PsychArchives</p>
              )}
              <RunLine run={runs.get(stage)} now={now} />
              {problems > 0 && (
                <a className="stage-problems" href={`#problems-${stage}`}>
                  <ToneIcon tone="bad" size={16} />
                  {problems} {problems === 1 ? "problem" : "problems"}
                </a>
              )}
              {live && (
                <div className="stage-live">
                  <p role="status" className="stage-running">
                    Running: {stepLabel(live.step)}
                  </p>
                  {hasCount && <p className="hint-line">Paper {live.position} of {live.total}</p>}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
