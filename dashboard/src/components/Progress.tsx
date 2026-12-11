import type { Progress as ProgressCounts } from "../api";

interface Props {
  progress: ProgressCounts;
  total: number;
}

export function Progress({ progress, total }: Props) {
  const share = (n: number) => (total > 0 ? `${Math.round((n / total) * 100)}%` : "0%");
  return (
    <section className="progress" aria-label="Progress">
      <div className="progress-item">
        <span className="progress-count">{progress.enriched}</span>
        <span className="progress-label">of {total} papers enriched</span>
        <span className="progress-bar" aria-hidden="true"><span style={{ width: share(progress.enriched) }} /></span>
      </div>
      <div className="progress-item">
        <span className="progress-count">{progress.completed}</span>
        <span className="progress-label">completed all steps</span>
        <span className="progress-note">
          {progress.notified} notified · {progress.nothing_to_send} nothing to send
        </span>
      </div>
    </section>
  );
}
