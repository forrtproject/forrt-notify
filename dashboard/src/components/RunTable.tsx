import type { Run } from "../api";
import { formatDateTime, formatDuration } from "../format";
import { ToneIcon } from "./Tone";

function Notes({ run, running }: { run: Run; running: boolean }) {
  if (run.finished_at === null) {
    return running ? <>Running</> : <span className="warn-text">Unfinished</span>;
  }
  if (!run.stopped_early) return null;
  const reason =
    typeof run.meta.stop_reason === "string" ? `: ${run.meta.stop_reason.replace(/_/g, " ")}` : "";
  return <span className="warn-text">{`Stopped early${reason}`}</span>;
}

const plain = (value: unknown): string => {
  if (value !== null && typeof value === "object") {
    return Object.entries(value)
      .map(([k, v]) => `${k}: ${plain(v)}`)
      .join(", ");
  }
  return String(value);
};

function Details({ run }: { run: Run }) {
  const rows: [string, string][] = [
    ["run_id", String(run.id)],
    ["source", run.source ?? "—"],
    ...Object.entries(run.meta).map(([k, v]): [string, string] => [k, plain(v)]),
  ];
  return (
    <details className="run-details">
      <summary>Details</summary>
      <dl>
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export function RunTable({ runs, running }: { runs: Run[]; running: boolean }) {
  if (runs.length === 0) return <div className="card empty">No runs yet</div>;
  return (
    <div className="card">
      <div className="table-wrap">
        <table className="data-table">
          <caption className="visually-hidden">Recent pipeline runs</caption>
          <thead>
            <tr>
              <th scope="col">Stage</th>
              <th scope="col">Started</th>
              <th scope="col">Duration</th>
              <th scope="col" className="num">Items</th>
              <th scope="col" className="num">Errors</th>
              <th scope="col">Notes</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.id}>
                <th scope="row">{run.stage}</th>
                <td>{formatDateTime(run.started_at)}</td>
                <td>{formatDuration(run.duration_seconds)}</td>
                <td className="num">{run.items_processed}</td>
                <td className="num">
                  {run.errors_count > 0 ? (
                    <span className="inline-tone t-bad">
                      <ToneIcon tone="bad" size={14} label />
                      {run.errors_count}
                    </span>
                  ) : (
                    run.errors_count
                  )}
                </td>
                <td>
                  <Notes run={run} running={running} />
                  <Details run={run} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
