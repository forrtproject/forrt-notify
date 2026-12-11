import { toneWord, ToneIcon, type Tone } from "./Tone";

export interface Signal {
  key: string;
  label: string;
  value: number | string;
  tone: Tone;
  hint: string;
  status?: string;
  href?: string;
}

interface Props {
  signals: Signal[];
  selected: string | null;
  onSelect: (status: string) => void;
}

export function Signals({ signals, selected, onSelect }: Props) {
  return (
    <ul className="signals">
      {signals.map((s) => {
        const body = (
          <>
            <span className="sg-head">
              <span className="sg-label">{s.label}</span>
              <span className="sg-verdict">
                <ToneIcon tone={s.tone} size={14} />
                {toneWord(s.tone)}
              </span>
            </span>
            <span className="sg-value">{s.value}</span>
            <span className="sg-caption">{s.hint}</span>
          </>
        );
        const cls = `signal t-${s.tone}`;
        const status = s.status;
        return (
          <li key={s.key}>
            {status ? (
              <button type="button" className={cls} aria-pressed={selected === status} onClick={() => onSelect(status)}>
                {body}
              </button>
            ) : s.href ? (
              <a className={cls} href={s.href}>{body}</a>
            ) : (
              <div className={cls}>{body}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
