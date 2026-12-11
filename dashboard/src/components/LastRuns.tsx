import { useEffect, useState } from "react";
import type { LastRun } from "../api";
import { formatRelative } from "../format";
import { stageLabel } from "../statuses";
import { ToneIcon } from "./Tone";

function Run({ run, now }: { run: LastRun; now: Date }) {
  const attention = run.stopped_early || run.errors_count > 0;
  return (
    <li className="last-run">
      <div className="last-run-row">
        <strong>{stageLabel(run.stage)}</strong>
        <span className="muted">finished {formatRelative(run.finished_at, now)}</span>
        <span>{run.items_processed} {run.items_processed === 1 ? "item" : "items"}</span>
        <span>{run.errors_count} {run.errors_count === 1 ? "error" : "errors"}</span>
      </div>
      {attention && (
        <div className="last-run-warn">
          <ToneIcon tone="warn" size={16} />
          <div>
            <strong>{run.title ?? (run.stopped_early ? "Stopped early" : "Finished with errors")}</strong>
            {run.hint && <span className="problem-hint">{run.hint}</span>}
            {!run.title && !run.stopped_early && <span className="problem-hint">See Problems.</span>}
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
        </div>
      )}
    </li>
  );
}

export function LastRuns({ runs }: { runs: LastRun[] | undefined }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 15_000);
    return () => clearInterval(id);
  }, []);
  if (!runs || runs.length === 0) return null;
  return (
    <section className="card" aria-labelledby="last-runs-h">
      <h2 className="card-h" id="last-runs-h">Last runs</h2>
      <ul className="last-runs">
        {runs.map((run) => <Run key={run.stage} run={run} now={now} />)}
      </ul>
    </section>
  );
}
