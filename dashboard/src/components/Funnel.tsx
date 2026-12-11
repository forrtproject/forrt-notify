export const PATH_STATUSES = ["ingested", "parsed", "enriched", "checked", "gated", "notified"];
export const OFF_PATH_STATUSES = ["skipped", "unsupported", "delivering", "delivery_failed"];

export const statusLabel = (status: string) => {
  const text = status.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

interface Props {
  counts: Record<string, number>;
  selected: string | null;
  onSelect: (status: string) => void;
}

export function Funnel({ counts, selected, onSelect }: Props) {
  const max = Math.max(1, ...PATH_STATUSES.map((s) => counts[s] ?? 0));
  return (
    <div>
      {PATH_STATUSES.map((status) => {
        const count = counts[status] ?? 0;
        return (
          <button
            key={status}
            type="button"
            className="funnel-row"
            aria-pressed={selected === status}
            onClick={() => onSelect(status)}
          >
            <span>{statusLabel(status)}</span>
            <span className="bar-track">
              <span className="bar-fill" style={{ width: `${(count / max) * 100}%` }} />
            </span>
            <span className="funnel-count">{count}</span>
          </button>
        );
      })}
      <div className="off-path">
        <span className="muted">Off path</span>
        {OFF_PATH_STATUSES.map((status) => (
          <button
            key={status}
            type="button"
            className="chip"
            aria-pressed={selected === status}
            onClick={() => onSelect(status)}
          >
            {`${statusLabel(status)} ${counts[status] ?? 0}`}
          </button>
        ))}
      </div>
    </div>
  );
}
