import type { CSSProperties } from "react";
import { band, type Band, type Score, type StageScores } from "../scores";

interface Props {
  total: number;
  stages: StageScores;
  runs: Score;
  onSelect: (status: string) => void;
  onRuns: () => void;
}

const ROWS: [keyof StageScores, string, string][] = [
  ["parse", "Parse", "ingested"],
  ["enrich", "Enrich", "parsed"],
  ["check", "Check", "enriched"],
  ["gate", "Gate", "checked"],
];

const BAND_CLASS: Record<Band, string> = {
  pass: "b-high",
  average: "b-low",
  fail: "b-very-low",
  none: "",
};

function Row({ label, result, onClick }: { label: string; result: Score; onClick: () => void }) {
  const { score, done, of } = result;
  const name = score === null ? `${label}: no data yet` : `${label}: ${score} out of 100, ${done} of ${of}`;
  return (
    <li>
      <button type="button" className="dim-row" aria-label={name} onClick={onClick}>
        <span className="dim-name">{label}</span>
        <span className="dim-track">
          {score === null ? (
            <span className="dim-empty">No data yet</span>
          ) : (
            <span
              className={`dim-fill ${BAND_CLASS[band(score)]}`}
              style={{ "--w": `${score}%` } as CSSProperties}
            />
          )}
        </span>
        <span className="dim-score">{score ?? "–"}</span>
      </button>
    </li>
  );
}

export function VerdictCard({ total, stages, runs, onSelect, onRuns }: Props) {
  return (
    <div className="verdict-card">
      <div className="vc-head">
        <span className="eyebrow">Documents tracked</span>
      </div>
      <div className="gauge-num">
        <span>{total}</span>
      </div>
      <ul className="dim-list">
        {ROWS.map(([key, label, bucket]) => (
          <Row key={key} label={label} result={stages[key]} onClick={() => onSelect(bucket)} />
        ))}
        <Row label="Runs" result={runs} onClick={onRuns} />
      </ul>
    </div>
  );
}
