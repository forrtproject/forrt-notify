import { useCallback, useEffect, useState } from "react";
import { getPapers, getReview, getSummary } from "./api";
import { NowRunning } from "./components/NowRunning";
import { Outcomes } from "./components/Outcomes";
import { Overview } from "./components/Overview";
import { PaperList } from "./components/PaperList";
import { Pipeline } from "./components/Pipeline";
import { Problems } from "./components/Problems";
import { Review } from "./components/Review";
import { Shell } from "./components/Shell";
import { ToneIcon } from "./components/Tone";
import { formatTime } from "./format";
import { countsOf, OUTCOMES, plural, SELECTABLE, selectionLabel, STAGES } from "./statuses";
import { usePoll } from "./usePoll";
import { useHashStatus } from "./useHashStatus";

const DEFAULT_ORDER = [...STAGES.flatMap((s) => (s.queue ? [s.queue] : [])), ...OUTCOMES];

export function App() {
  const summary = usePoll(getSummary);
  const review = usePoll(getReview);
  const [hashStatus, select] = useHashStatus();
  const failed = summary.error ?? review.error;
  const lastGood = summary.clock.get();
  const data = summary.data;
  const actions = data?.actions ?? false;
  const counts = countsOf(data?.documents ?? {}, data?.progress.nothing_to_send ?? 0);

  const hashValid = hashStatus && SELECTABLE.includes(hashStatus) ? hashStatus : null;
  const [pinned, setPinned] = useState<string | null>(null);
  const firstFilled = DEFAULT_ORDER.find((s) => counts.of(s) > 0) ?? DEFAULT_ORDER[0];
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
        {data && (
          <>
            <Overview summary={data} counts={counts} reviewCount={review.data?.length ?? 0} />
            <Pipeline summary={data} counts={counts} selected={selected} onSelect={select} />
            <NowRunning running={data.running} />
            <Outcomes
              counts={counts}
              notified={data.progress.notified}
              nothingToSend={data.progress.nothing_to_send}
              problemsByStatus={data.problems_by_status}
              selected={selected}
              onSelect={select}
            />
            <section className="card" aria-labelledby="papers-h">
              <h2 className="card-h" id="papers-h">
                {selectionLabel(selected)} · {plural(counts.of(selected), "paper")}
              </h2>
              <PaperList key={selected} load={loadPapers} actions={actions} empty="No papers here" />
            </section>
            <Problems problems={data.problems} actions={actions} />
            <Review items={review.data} actions={actions} />
          </>
        )}
      </div>
    </Shell>
  );
}
