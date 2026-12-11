import { useState } from "react";
import { getRuns, getSummary } from "./api";
import { DocumentList } from "./components/DocumentList";
import { Funnel } from "./components/Funnel";
import { Header } from "./components/Header";
import { RunsTable } from "./components/RunsTable";
import { Tiles } from "./components/Tiles";
import { formatTime } from "./format";
import { usePoll } from "./usePoll";

export function App() {
  const summary = usePoll(getSummary);
  const runs = usePoll(() => getRuns());
  const [selected, setSelected] = useState<string | null>(null);
  const failed = summary.error ?? runs.error;
  const lastGood = summary.updatedAt;

  return (
    <main>
      <Header
        database={summary.data?.database ?? ""}
        lease={summary.data?.lease}
        updatedAt={lastGood}
      />
      {failed && (
        <div role="alert" className="alert">
          {lastGood
            ? `Couldn't load data. Showing data from ${formatTime(lastGood.toISOString())}.`
            : "Couldn't load data yet."}
        </div>
      )}
      <section aria-label="Funnel">
        <h2>Documents by stage</h2>
        {summary.data && (
          <Funnel
            counts={summary.data.documents}
            selected={selected}
            onSelect={(status) => setSelected((cur) => (cur === status ? null : status))}
          />
        )}
        {selected && <DocumentList status={selected} onClose={() => setSelected(null)} />}
      </section>
      <section aria-label="Findings, review queue and notifications">
        {summary.data && <Tiles summary={summary.data} />}
      </section>
      <section aria-label="Runs">
        <h2>Recent runs</h2>
        {runs.data && <RunsTable runs={runs.data} running={Boolean(summary.data?.lease)} />}
      </section>
    </main>
  );
}
