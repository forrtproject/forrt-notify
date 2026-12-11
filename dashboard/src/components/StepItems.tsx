import { useState } from "react";
import { getStepItems, type StepPage } from "../api";
import { formatDateTime } from "../format";
import { usePoll } from "../usePoll";
import { Skeleton } from "./Charts";

const PAGE = 10;
export const ITEMS_HEIGHT = 520;

const DATE_COLUMNS = new Set(["Published", "Parsed", "Sent", "Gated"]);
const DOI_COLUMNS = new Set(["DOI", "Cited DOI", "Evidence DOI"]);
const NUMBER_COLUMNS = new Set(["References", "Distance", "Findings"]);

function Cell({ column, value }: { column: string; value: string | number | null }) {
  if (value === null) return <>—</>;
  if (DATE_COLUMNS.has(column)) return <>{formatDateTime(String(value))}</>;
  return <>{value}</>;
}

export function StepItems({ step, title }: { step: string; title: string }) {
  const first = usePoll(() => getStepItems(step, PAGE, 0));
  // Once the reader asks for more, the list is frozen so polling cannot shift rows under them.
  const [loaded, setLoaded] = useState<StepPage | null>(null);
  const [failed, setFailed] = useState(false);
  const page = loaded ?? first.data;

  if (!page) return <Skeleton height={ITEMS_HEIGHT} />;

  const more = async () => {
    setFailed(false);
    try {
      const next = await getStepItems(step, PAGE, page.rows.length);
      setLoaded({ ...next, rows: [...page.rows, ...next.rows] });
    } catch {
      setFailed(true);
    }
  };

  return (
    <section className="card step-items" aria-label={title} style={{ minHeight: ITEMS_HEIGHT }}>
      <header className="card-head">
        <h3 className="card-h">{title}</h3>
      </header>
      {page.rows.length === 0 ? (
        <div className="empty">Nothing yet for this step.</div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <caption className="visually-hidden">{title}</caption>
            <thead>
              <tr>
                {page.columns.map((c) => (
                  <th key={c} scope="col" className={NUMBER_COLUMNS.has(c) ? "num" : undefined}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {page.rows.map((row, i) => (
                <tr key={i}>
                  {row.map((value, j) => {
                    const column = page.columns[j];
                    const cls = [DOI_COLUMNS.has(column) && "mono", NUMBER_COLUMNS.has(column) && "num"].filter(Boolean).join(" ") || undefined;
                    return j === 0 ? (
                      <th key={j} scope="row">{value}</th>
                    ) : (
                      <td key={j} className={cls}>
                        <Cell column={column} value={value} />
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <footer className="step-foot">
        <span className="muted">{`Showing ${page.rows.length} of ${page.total}`}</span>
        {failed && <span role="alert" className="warn-text">Couldn't load more.</span>}
        {page.rows.length < page.total && (
          <button type="button" className="btn-secondary" onClick={() => void more()}>
            Show 10 more
          </button>
        )}
      </footer>
    </section>
  );
}
