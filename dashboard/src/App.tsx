import { useCallback, useState } from "react";
import { getActivity, getRuns, getSummary, type Activity, type Run, type Summary } from "./api";
import {
  activityAnswer,
  findingsAnswer,
  notificationsAnswer,
  reviewAnswer,
  runsAnswer,
  stagesAnswer,
  totalDocuments,
} from "./answers";
import { DocumentList } from "./components/DocumentList";
import { ActivityChart, CHART_HEIGHT, FindingChart, ProviderChart, RunChart, Skeleton, StageChart } from "./components/Charts";
import { Rail, type RailItem } from "./components/Rail";
import { RunTable } from "./components/RunTable";
import { SectionHeader } from "./components/SectionHeader";
import { Shell } from "./components/Shell";
import { Signals, type Signal } from "./components/Signals";
import { Steps } from "./components/Steps";
import { StatusTable, type StatusRow } from "./components/StatusTable";
import { ToneIcon, type Tone } from "./components/Tone";
import { VerdictCard } from "./components/VerdictCard";
import { formatTime } from "./format";
import { runScore, stageScores } from "./scores";
import { statusLabel } from "./statuses";
import { stepsAnswer } from "./steps";
import { usePoll } from "./usePoll";

const count = (documents: Record<string, number>, status: string) => documents[status] ?? 0;
const sumOf = (counts: Record<string, number>) => Object.values(counts).reduce((a, b) => a + b, 0);

function signals({ documents, review }: Summary): Signal[] {
  const ingested = count(documents, "ingested");
  const inProgress = ["parsed", "enriched", "checked"].reduce((a, s) => a + count(documents, s), 0);
  const notified = count(documents, "notified");
  const skipped = count(documents, "skipped") + count(documents, "unsupported");
  const failed = count(documents, "delivery_failed");
  return [
    { key: "ingested", label: "Ingested waiting", value: ingested, tone: ingested > 0 ? "warn" : "none", hint: "Waiting to be parsed", status: "ingested" },
    { key: "progress", label: "In progress", value: inProgress, tone: inProgress > 0 ? "warn" : "none", hint: "Parsed, enriched or checked" },
    { key: "notified", label: "Notified", value: notified, tone: notified > 0 ? "good" : "none", hint: "Delivered to authors", status: "notified" },
    { key: "skipped", label: "Skipped", value: skipped, tone: "none", hint: "Skipped or unsupported" },
    { key: "review", label: "Pending review", value: review.pending, tone: review.pending > 0 ? "warn" : "none", hint: "Waiting for a person", href: "#review" },
    { key: "failed", label: "Failed deliveries", value: failed, tone: failed > 0 ? "bad" : "good", hint: "Could not be delivered", status: "delivery_failed" },
  ];
}

const RAIL: { id: string; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "steps", label: "Steps" },
  { id: "stages", label: "Stages" },
  { id: "activity", label: "Activity" },
  { id: "runs", label: "Runs" },
  { id: "findings", label: "Findings" },
  { id: "review", label: "Review queue" },
  { id: "notifications", label: "Notifications" },
];

function railItems(
  data: Summary | null,
  activity: Activity | null,
  runs: Run[] | null,
  tones: Record<string, Tone>,
): RailItem[] {
  const counts: Record<string, number | null> = {
    overview: data && totalDocuments(data.documents),
    steps: runs && STEP_COUNT,
    stages: data && Object.keys(data.documents).length,
    activity: activity && activity.days.reduce((a, d) => a + sumOf(d.statuses), 0),
    runs: runs && runs.length,
    findings: data && data.findings.length,
    review: data && data.review.pending,
    notifications: data && sumOf(data.notifications),
  };
  return RAIL.map(({ id, label }) => ({ id, label, tone: tones[id] ?? "none", count: counts[id] ?? null }));
}

const STEP_COUNT = 6;
const ACTIVITY_DAYS = 30;
const getActivityWindow = () => getActivity(ACTIVITY_DAYS);
const getRecentRuns = () => getRuns();

const VERDICT_HEIGHT = 300;
const SIGNAL_COUNT = 6;
const SIGNAL_HEIGHT = 100;
const NOTIFICATION_HEIGHT = 120;
// Card chrome around a chart: padding, title row and summary line.
const CARD = (chart: number) => chart + 110;
const PROVIDER_CARD = CARD(CHART_HEIGHT.providers);

const scrollToRuns = () => document.getElementById("runs")?.scrollIntoView?.();

export function App() {
  const summary = usePoll(getSummary);
  const runs = usePoll(getRecentRuns);
  const activity = usePoll(getActivityWindow, 30000);
  const [selected, setSelected] = useState<string | null>(null);
  const failed = summary.error ?? runs.error ?? activity.error;
  const lastGood = summary.clock.get();
  const open = useCallback((status: string) => setSelected(status), []);
  const toggle = useCallback((status: string) => setSelected((cur) => (cur === status ? null : status)), []);
  const close = useCallback(() => setSelected(null), []);

  const data = summary.data;
  const runList = runs.data;
  const activityData = activity.data;
  const stepAnswer = runList && stepsAnswer(runList);
  const stageAnswer = data && stagesAnswer(data);
  const runAnswer = runList && runsAnswer(runList);
  const activityAnswerValue = activityData && activityAnswer(activityData, ACTIVITY_DAYS);
  const findAnswer = data && findingsAnswer(data);
  const revAnswer = data && reviewAnswer(data);
  const notifyAnswer = data && notificationsAnswer(data);

  const notificationRows: StatusRow[] = data
    ? Object.entries(data.notifications).map(([status, n]) => ({
        key: status,
        label: statusLabel(status),
        count: n,
        tone: status === "failed" && n > 0 ? "bad" : undefined,
      }))
    : [];

  const rail = railItems(data, activityData, runList, {
    steps: stepAnswer?.tone ?? "none",
    stages: stageAnswer?.tone ?? "none",
    activity: activityAnswerValue?.tone ?? "none",
    runs: runAnswer?.tone ?? "none",
    findings: findAnswer?.tone ?? "none",
    review: revAnswer?.tone ?? "none",
    notifications: notifyAnswer?.tone ?? "none",
  });

  return (
    <Shell lease={data?.lease} clock={summary.clock}>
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
        <section className="hero" id="overview" aria-label="Overview">
          <div className="hero-grid">
            <div className="hero-id">
              <span className="eyebrow">Pipeline progress</span>
              <h1 className="hero-title">FORRT Notify</h1>
              {data?.database && (
                <div className="hero-tags">
                  <code className="chip">{data.database}</code>
                </div>
              )}
              <p className="hero-lede">Live progress of the notification pipeline, refreshed every few seconds.</p>
            </div>
            {data && runList ? (
              <VerdictCard
                total={totalDocuments(data.documents)}
                stages={stageScores(data.documents)}
                runs={runScore(runList)}
                onSelect={open}
                onRuns={scrollToRuns}
              />
            ) : (
              <Skeleton height={VERDICT_HEIGHT} />
            )}
          </div>
          {data ? (
            <Signals signals={signals(data)} selected={selected} onSelect={toggle} />
          ) : (
            <ul className="signals" aria-hidden="true">
              {Array.from({ length: SIGNAL_COUNT }, (_, i) => (
                <li key={i}>
                  <Skeleton height={SIGNAL_HEIGHT} />
                </li>
              ))}
            </ul>
          )}
          {activityData ? <ProviderChart providers={activityData.providers} /> : <Skeleton height={PROVIDER_CARD} />}
        </section>
        <div className="layout">
          <Rail items={rail} />
          <div className="sections">
            <SectionHeader id="steps" question="How is each step doing?" answer={stepAnswer} />
            <Steps />
            <SectionHeader id="stages" question="Where are the documents?" answer={stageAnswer} />
            {data ? <StageChart documents={data.documents} onSelect={toggle} /> : <Skeleton height={CARD(CHART_HEIGHT.stages)} />}
            {selected && <DocumentList status={selected} onClose={close} />}
            <SectionHeader id="activity" question="When did documents arrive?" answer={activityAnswerValue} />
            {activityData ? <ActivityChart activity={activityData} /> : <Skeleton height={CARD(CHART_HEIGHT.activity)} />}
            <SectionHeader id="runs" question="Are runs succeeding?" answer={runAnswer} />
            {runList ? (
              runList.length === 0 ? (
                <div className="card empty">No runs yet</div>
              ) : (
                <RunChart runs={runList} details={<RunTable runs={runList} running={Boolean(data?.lease)} />} />
              )
            ) : (
              <Skeleton height={CARD(CHART_HEIGHT.runs)} />
            )}
            <SectionHeader id="findings" question="What did the checks find?" answer={findAnswer} />
            {data ? <FindingChart findings={data.findings} /> : <Skeleton height={CARD(CHART_HEIGHT.findings)} />}
            <SectionHeader id="review" question="Is anything waiting for a person?" answer={revAnswer} />
            <SectionHeader id="notifications" question="What was sent?" answer={notifyAnswer} />
            <div className="alert alert-warn">
              <ToneIcon tone="warn" />
              <span>Dry run: notifications are written to files, never emailed.</span>
            </div>
            {data ? (
              notificationRows.length > 0 && (
                <StatusTable caption="Notifications by status" head={["Status", "Notifications"]} rows={notificationRows} />
              )
            ) : (
              <Skeleton height={NOTIFICATION_HEIGHT} />
            )}
          </div>
        </div>
      </div>
    </Shell>
  );
}
