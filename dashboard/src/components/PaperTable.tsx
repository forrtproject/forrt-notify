import type { Paper, PaperError } from "../api";
import { retryPaper } from "../api";
import { formatDate, formatRelative } from "../format";
import { stageLabel } from "../statuses";
import { ActionButton } from "./ActionButton";

export function problemText({ error }: Paper, now: Date = new Date()): string {
  if (!error) return "";
  const tries = `${error.attempts} ${error.attempts === 1 ? "try" : "tries"}`;
  const ago = formatRelative(error.last_at, now);
  if (error.kind === "skipped") return `Skipped: ${error.reason} · ${ago}`;
  if (error.kind === "parked") return `Delivery parked after ${tries} · ${ago}`;
  return `${stageLabel(error.stage)} failed: ${error.reason} · ${tries} · ${ago}`;
}

function tries(error: PaperError) {
  return `${error.attempts} ${error.attempts === 1 ? "try" : "tries"}`;
}

export function ProblemCell({ error, now = new Date() }: { error: PaperError; now?: Date }) {
  if (!error.title) return <>{problemText({ error } as Paper, now)}</>;
  return (
    <>
      <strong>{error.title}</strong>
      {error.hint && <span className="problem-hint">{error.hint}</span>}
      <span className="problem-meta">{stageLabel(error.stage)} · {tries(error)} · {formatRelative(error.last_at, now)}</span>
      <details className="problem-detail">
        <summary>Technical detail</summary>
        <dl>
          <dt>Reason</dt>
          <dd className="mono">{error.reason}</dd>
          {error.message && (
            <>
              <dt>Message</dt>
              <dd className="mono">{error.message}</dd>
            </>
          )}
        </dl>
      </details>
    </>
  );
}

export function PaperTable({ rows, actions }: { rows: Paper[]; actions: boolean }) {
  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            <th scope="col">Title</th>
            <th scope="col">Published</th>
            <th scope="col" className="num">References</th>
            <th scope="col" className="num">Findings</th>
            <th scope="col">Problem</th>
            {actions && <th scope="col"><span className="visually-hidden">Retry</span></th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((paper) => (
            <tr key={paper.source_id}>
              <th scope="row" className="title-cell">
                {paper.doi ? (
                  <a href={`https://doi.org/${paper.doi}`} target="_blank" rel="noreferrer">{paper.title}</a>
                ) : (
                  paper.title
                )}
              </th>
              <td>{formatDate(paper.published_at)}</td>
              <td className="num">{paper.references}</td>
              <td className="num">{paper.findings}</td>
              <td className={`problem-cell is-${paper.error?.kind ?? "failed"}`}>{paper.error && <ProblemCell error={paper.error} />}</td>
              {actions && (
                <td>
                  {paper.retry_stage && (
                    <ActionButton
                      label="Retry"
                      ariaLabel={`Retry ${paper.title}`}
                      request={async () => {
                        await retryPaper(paper.source_id);
                        return "Queued";
                      }}
                    />
                  )}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
