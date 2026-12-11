import { useCallback, useEffect, useState } from "react";
import { getPapers, getReview, getSummary } from "./api";
import { LastRuns } from "./components/LastRuns";
import { NowRunning } from "./components/NowRunning";
import { Problems } from "./components/Problems";
import { PaperList } from "./components/PaperList";
import { Progress } from "./components/Progress";
import { Review } from "./components/Review";
import { Shell } from "./components/Shell";
import { Stages } from "./components/Stages";
import { ToneIcon } from "./components/Tone";
import { formatTime } from "./format";
import { ALL_STATUSES, statusLabel } from "./statuses";
import { usePoll } from "./usePoll";
import { useHashStatus } from "./useHashStatus";

export function App() {
  const summary = usePoll(getSummary);
  const review = usePoll(getReview);
  const [hashStatus, select] = useHashStatus();
  const failed = summary.error ?? review.error;
  const lastGood = summary.clock.get();
  const data = summary.data;
  const actions = data?.actions ?? false;

  const hashValid = hashStatus && ALL_STATUSES.includes(hashStatus) ? hashStatus : null;
  const [pinned, setPinned] = useState<string | null>(null);
  const firstFilled = ALL_STATUSES.find((s) => (data?.documents[s] ?? 0) > 0) ?? ALL_STATUSES[0];
  const selected = hashValid ?? pinned ?? firstFilled;

  useEffect(() => {
    if (data && !hashValid && pinned === null) {
      setPinned(firstFilled);
      window.history.replaceState(null, "", `#status=${encodeURIComponent(firstFilled)}`);
    }
  }, [data, hashValid, pinned, firstFilled]);

  const loadPapers = useCallback(
    (limit: number, offset: number) => getPapers(selected, limit, offset),
    [selected],
  );

  return (
    <Shell lease={data?.lease} actions={data?.actions} clock={summary.clock}>
      <div className="page">
        {failed && (
          <div role="alert" className="alert alert-bad">
            <ToneIcon tone="bad" />
            <span>
              {failed.message === "HTTP 404"
                ? "The dashboard server is older than this page. Restart forrt-notify dashboard."
                : lastGood
                  ? `Couldn't load data. Showing data from ${formatTime(lastGood.toISOString())}.`
                  : "Couldn't load data yet."}
            </span>
          </div>
        )}
        <div className="alert alert-warn">
          <ToneIcon tone="warn" />
          <span>Email is off: notifications are written to files, never sent.</span>
        </div>
        {data && (
          <>
            <NowRunning running={data.running} />
            <LastRuns runs={data.last_runs} />
            <Progress progress={data.progress} total={Object.values(data.documents).reduce((a, b) => a + b, 0)} />
            <Stages documents={data.documents} problemsByStatus={data.problems_by_status} selected={selected} onSelect={select} />
            <section className="card" aria-labelledby="papers-h">
              <h2 className="card-h" id="papers-h">{statusLabel(selected)} papers</h2>
              <PaperList key={selected} load={loadPapers} actions={actions} empty="No papers at this stage" />
            </section>
            <Problems problems={data.problems} actions={actions} />
            <Review items={review.data} actions={actions} />
          </>
        )}
      </div>
    </Shell>
  );
}
