import { plural } from "../statuses";

interface Props {
  label: string;
  count: number;
  note?: string;
  problems?: number;
  pressed: boolean;
  ariaLabel?: string;
  onSelect: () => void;
}

export function Tile({ label, count, note, problems, pressed, ariaLabel, onSelect }: Props) {
  return (
    <button type="button" className="tile" aria-pressed={pressed} aria-label={ariaLabel} onClick={onSelect}>
      <span className="tile-label">{label}</span>
      <span className="tile-count">
        {count} <span className="tile-unit">{count === 1 ? "paper" : "papers"}</span>
      </span>
      {note && <span className="tile-note">{note}</span>}
      {problems ? <span className="badge-bad">{plural(problems, "problem")}</span> : null}
    </button>
  );
}
