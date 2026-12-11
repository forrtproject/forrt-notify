import type { Run } from "../api";
import { formatDateTime, formatDuration } from "../format";

function Notes({ run, running }: { run: Run; running: boolean }) {
  if (run.finished_at === null) {
    return running ? <>Running</> : <span className="warn">Unfinished</span>;
  }
  if (!run.stopped_early) return null;
  const reason =
    typeof run.meta.stop_reason === "string" ? `: ${run.meta.stop_reason.replace(/_/g, " ")}` : "";
  return <span className="warn">{`Stopped early${reason}`}</span>;
}

export function RunsTable({ runs, running }: { runs: Run[]; running: boolean }) {
  if (runs.length === 0) return <p className="muted">No runs yet</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th scope="col">Stage</th>
            <th scope="col">Started</th>
            <th scope="col" className="num">Duration</th>
            <th scope="col" className="num">Items</th>
            <th scope="col" className="num">Errors</th>
            <th scope="col">Notes</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.id}>
              <td>{run.stage}</td>
              <td>{formatDateTime(run.started_at)}</td>
              <td className="num">{formatDuration(run.duration_seconds)}</td>
              <td className="num">{run.items_processed}</td>
              <td className={run.errors_count > 0 ? "num danger" : "num"}>{run.errors_count}</td>
              <td>
                <Notes run={run} running={running} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
