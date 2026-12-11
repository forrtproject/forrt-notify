import { OUTCOMES, statusLabel, type Counts } from "../statuses";
import { Tile } from "./Tile";

interface Props {
  counts: Counts;
  notified: number;
  nothingToSend: number;
  problemsByStatus: Record<string, number>;
  selected: string;
  onSelect: (status: string) => void;
}

export function Outcomes({ counts, notified, nothingToSend, problemsByStatus, selected, onSelect }: Props) {
  return (
    <section className="block" aria-labelledby="outcomes-h">
      <h2 className="block-h" id="outcomes-h">Finished and stopped</h2>
      <ul className="tiles">
        {OUTCOMES.map((status) => (
          <li key={status}>
            <Tile
              label={statusLabel(status)}
              count={counts.of(status)}
              note={status === "done" ? `${notified} notified · ${nothingToSend} nothing to send` : undefined}
              problems={problemsByStatus[status]}
              pressed={selected === status}
              onSelect={() => onSelect(status)}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}
