import type { Paper } from "../api";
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
              <td className="problem-cell">{problemText(paper)}</td>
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
