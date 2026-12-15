import { OUTCOMES, statusLabel, type Counts } from "../statuses";
import { Tile } from "./Tile";

interface Props {
  counts: Counts;
  problemsByStatus: Record<string, number>;
  selected: string;
  onSelect: (status: string) => void;
}

export function Outcomes({ counts, problemsByStatus, selected, onSelect }: Props) {
  return (
    <section className="block" aria-labelledby="outcomes-h">
      <h2 className="block-h" id="outcomes-h">Finished and stopped</h2>
      <ul className="tiles">
        {OUTCOMES.map((status) => (
          <li key={status}>
            <Tile
              label={statusLabel(status)}
              count={counts.of(status)}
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
