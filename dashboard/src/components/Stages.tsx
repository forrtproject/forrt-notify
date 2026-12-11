import { OFF_PATH_STATUSES, PATH_STATUSES, statusLabel } from "../statuses";

interface Props {
  documents: Record<string, number>;
  problemsByStatus: Record<string, number>;
  selected: string;
  onSelect: (status: string) => void;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function Stages({ documents, problemsByStatus, selected, onSelect }: Props) {
  const tile = (status: string) => (
    <li key={status}>
      <button type="button" className="tile" aria-pressed={selected === status} onClick={() => onSelect(status)}>
        <span className="tile-label">{statusLabel(status)}</span>
        <span className="tile-count">{documents[status] ?? 0}</span>
        {problemsByStatus[status] ? <span className="badge-bad">{plural(problemsByStatus[status], "problem")}</span> : null}
      </button>
    </li>
  );

  return (
    <nav className="stages" aria-label="Pipeline stages">
      <ul className="tiles">{PATH_STATUSES.map(tile)}</ul>
      <ul className="tiles tiles-off" aria-label="Off the main path">
        {OFF_PATH_STATUSES.map(tile)}
      </ul>
    </nav>
  );
}
