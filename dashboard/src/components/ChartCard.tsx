import { useId, useState, type ReactNode } from "react";

export interface TableData {
  caption: string;
  columns: string[];
  rows: ReactNode[][];
}

interface Props {
  title: string;
  summary: ReactNode;
  table: TableData;
  minHeight: number;
  aside?: ReactNode;
  children: ReactNode;
}

const ICON = { width: 16, height: 16, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", strokeWidth: 1.4, "aria-hidden": true } as const;

function ViewIcon({ table }: { table: boolean }) {
  return table ? (
    <svg {...ICON}>
      <path d="M2 14V7M6 14V3M10 14V9M14 14V5" strokeLinecap="round" />
    </svg>
  ) : (
    <svg {...ICON}>
      <rect x="2" y="3" width="12" height="10" rx="1.5" />
      <path d="M2 7h12M6 7v6" />
    </svg>
  );
}

export function ChartCard({ title, summary, table, minHeight, aside, children }: Props) {
  const [view, setView] = useState<"chart" | "table">("chart");
  const headingId = useId();
  return (
    <section className="card chart-card" aria-labelledby={headingId}>
      <header className="card-head">
        <div className="card-titles">
          <h3 id={headingId} className="card-h">{title}</h3>
          <p className="card-summary">{summary}</p>
        </div>
        <div className="card-tools">
          {aside}
          <button
            type="button"
            className="ghost-btn"
            aria-pressed={view === "table"}
            onClick={() => setView((v) => (v === "chart" ? "table" : "chart"))}
          >
            <ViewIcon table={view === "chart"} />
            {view === "chart" ? "Data" : "Chart"}
            <span className="visually-hidden"> view of {title}</span>
          </button>
        </div>
      </header>
      <div className="card-body" style={{ minHeight }}>
        {view === "table" ? (
          <div className="table-wrap">
            <table className="data-table">
              <caption className="visually-hidden">{table.caption}</caption>
              <thead>
                <tr>{table.columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr>
              </thead>
              <tbody>
                {table.rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((v, j) => (j === 0 ? <th key={j} scope="row">{v}</th> : <td key={j}>{v}</td>))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
