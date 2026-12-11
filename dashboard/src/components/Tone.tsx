export type Tone = "good" | "warn" | "bad" | "none";

export interface Answer {
  tone: Tone;
  verdict: string;
  text: string;
}

const WORD: Record<Tone, string> = { good: "OK", warn: "Attention", bad: "Problem", none: "No data" };

const SHAPES: Record<Tone, string> = {
  good: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM10.5 16.5l-4-4 1.4-1.4 2.6 2.6 5.6-5.6 1.4 1.4z",
  bad: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM8.2 9.6 9.6 8.2 12 10.6 14.4 8.2 15.8 9.6 13.4 12 15.8 14.4 14.4 15.8 12 13.4 9.6 15.8 8.2 14.4 10.6 12z",
  none: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM7 11h10v2H7z",
  warn: "M12 2.5 22.5 20.5h-21zM11 9h2v6h-2zM11 16.5h2v2h-2z",
};

export const toneWord = (tone: Tone) => WORD[tone];

export function ToneIcon({ tone, size = 18, label }: { tone: Tone; size?: number; label?: boolean }) {
  return (
    <span className={`tone-icon t-${tone}`}>
      <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <path d={SHAPES[tone]} fillRule="evenodd" stroke="currentColor" strokeWidth="1" strokeLinejoin="round" />
      </svg>
      {label && <span className="visually-hidden">{WORD[tone]}</span>}
    </span>
  );
}

export function Verdict({ tone, children }: { tone: Tone; children: string }) {
  return (
    <span className={`verdict t-${tone}`}>
      <ToneIcon tone={tone} size={16} />
      {children}
    </span>
  );
}
