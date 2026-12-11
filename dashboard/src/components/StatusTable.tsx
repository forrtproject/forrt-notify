import { ToneIcon, type Tone } from "./Tone";

export interface StatusRow {
  key: string;
  label: string;
  count: number;
  tone?: Tone;
  onSelect?: () => void;
  pressed?: boolean;
}

interface Props {
  caption: string;
  head: [string, string];
  rows: StatusRow[];
}

export function StatusTable({ caption, head, rows }: Props) {
  return (
    <div className="card">
      <div className="table-wrap">
        <table className="data-table">
          <caption className="visually-hidden">{caption}</caption>
          <thead>
            <tr>
              <th scope="col">{head[0]}</th>
              <th scope="col" className="num">{head[1]}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <th scope="row">
                  {r.onSelect ? (
                    <button type="button" className="cell-btn" aria-pressed={r.pressed} onClick={r.onSelect}>
                      {r.label}
                    </button>
                  ) : (
                    r.label
                  )}
                </th>
                <td className="num">
                  {r.tone && r.tone !== "none" ? (
                    <span className={`inline-tone t-${r.tone}`}>
                      <ToneIcon tone={r.tone} size={14} label />
                      {r.count}
                    </span>
                  ) : (
                    r.count
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
