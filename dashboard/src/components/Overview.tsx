import type { ReactNode } from "react";
import type { Summary } from "../api";
import type { Counts } from "../statuses";
import { ToneIcon } from "./Tone";

const NEVER_ENRICHED = ["skipped", "unsupported"];

interface StatProps {
  label: string;
  tone?: "bad" | "warn";
  href?: string;
  sub?: ReactNode;
  children: ReactNode;
}

function Stat({ label, tone, href, sub, children }: StatProps) {
  return (
    <div className={`stat${tone ? ` t-${tone}` : ""}`}>
      <dt>{label}</dt>
      <dd>
        <span className="stat-value">
          {tone && <ToneIcon tone={tone} size={16} />}
          {href ? <a className="stat-link" href={href}>{children}</a> : children}
        </span>
        {sub}
      </dd>
    </div>
  );
}

interface Props {
  summary: Summary;
  counts: Counts;
  reviewCount: number;
}

export function Overview({ summary, counts, reviewCount }: Props) {
  const { documents, progress } = summary;
  const excluded = NEVER_ENRICHED.reduce((a, s) => a + (documents[s] ?? 0), 0);
  const eligible = counts.papers - excluded;
  const share = eligible > 0 ? Math.min(100, Math.round((progress.enriched / eligible) * 100)) : 0;
  const problems = Object.values(summary.problems).reduce((a, b) => a + b, 0);
  return (
    <section className="card" aria-label="Overview">
      <dl className="overview">
        <Stat label="Papers">{counts.papers}</Stat>
        <Stat label="Enriched" sub={<span className="bar" aria-hidden="true"><span style={{ width: `${share}%` }} /></span>}>
          {progress.enriched} <span className="stat-of">of {eligible}</span>
        </Stat>
        <Stat label="Completed" sub={<span className="stat-sub">{progress.notified} notified · {progress.nothing_to_send} nothing to send</span>}>
          {progress.completed}
        </Stat>
        <Stat label="Problems" tone={problems > 0 ? "bad" : undefined} href={problems > 0 ? "#problems" : undefined}>
          {problems}
        </Stat>
        <Stat label="Needs review" tone={reviewCount > 0 ? "warn" : undefined} href={reviewCount > 0 ? "#review" : undefined}>
          {reviewCount}
        </Stat>
      </dl>
    </section>
  );
}
