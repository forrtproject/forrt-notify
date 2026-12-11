import { useEffect, useState } from "react";
import type { Running } from "../api";
import { formatAge } from "../format";
import { ToneIcon } from "./Tone";

const STALE_MS = 2 * 60_000;

const STEP_LABELS: Record<string, string> = {
  fetching: "Fetching new preprints",
  saving: "Saving preprint",
  downloading: "Downloading the file",
  converting: "Converting to PDF",
  extracting: "Extracting references",
  saving_references: "Saving references",
  looking_up: "Looking up references",
  checking: "Running checks",
  gating: "Gating findings",
  delivering: "Writing the notification (email is off)",
};

export const stepLabel = (step: string | null) => (step === null ? "Starting…" : (STEP_LABELS[step] ?? step));

function useNow(intervalMs = 1000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

export function NowRunning({ running }: { running: Running | null | undefined }) {
  const now = useNow();
  if (!running) return null;

  const { paper, step, detail, updated_at } = running;
  const lastSeen = updated_at ?? running.started_at;
  const stale = now.getTime() - new Date(lastSeen).getTime() > STALE_MS;

  return (
    <section className="card now-running" aria-labelledby="now-h">
      <div className="card-head">
        <h2 className="card-h" id="now-h">Now running</h2>
        <span className="muted">Started {formatAge(running.started_at, now)}</span>
      </div>
      {paper && (
        <p className="now-paper">
          {paper.doi ? (
            <a href={`https://doi.org/${paper.doi}`} target="_blank" rel="noreferrer">{paper.title}</a>
          ) : (
            paper.title
          )}
        </p>
      )}
      <p className="now-step">
        <strong aria-live="polite">{stepLabel(step)}</strong>
        {detail && <span className="muted"> · {detail}</span>}
      </p>
      {stale ? (
        <p className="now-stale">
          <ToneIcon tone="warn" size={16} /> No update for {formatAge(lastSeen, now).replace(" ago", "")}
        </p>
      ) : (
        updated_at && <p className="hint-line">Updated {formatAge(updated_at, now)}</p>
      )}
    </section>
  );
}
