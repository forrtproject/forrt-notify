import { fireEvent, render, screen, within } from "@testing-library/react";
import type { LastRun, Paper, Running } from "../api";
import { LastRuns } from "./LastRuns";
import { NowRunning, stepLabel } from "./NowRunning";
import { PaperTable } from "./PaperTable";

const ago = (ms: number) => new Date(Date.now() - ms).toISOString();

const running = (over: Partial<Running> = {}): Running => ({
  stage: "enrich",
  started_at: ago(5 * 60_000),
  step: "looking_up",
  detail: "Reference 3 of 40: Smith 2020",
  position: 2,
  total: 8,
  updated_at: ago(4_000),
  paper: { source_id: "p1", title: "A preprint", doi: "10.1/abc" },
  ...over,
});

test("nothing running shows a muted line and no card", () => {
  render(<NowRunning running={null} />);
  expect(screen.getByText("Nothing running")).toBeInTheDocument();
  expect(screen.queryByRole("region")).toBeNull();
});

test("the card shows stage, position, step, detail, link and freshness", () => {
  render(<NowRunning running={running()} />);
  const card = screen.getByRole("region", { name: /Now running: Enrich/ });
  expect(card).toHaveTextContent("paper 2 of 8 · started 5 min ago");
  expect(within(card).getByRole("link", { name: "A preprint" })).toHaveAttribute("href", "https://doi.org/10.1/abc");
  expect(card).toHaveTextContent("Looking up references");
  expect(card).toHaveTextContent("Reference 3 of 40: Smith 2020");
  expect(card).toHaveTextContent("Updated 4 s ago");
  expect(card.querySelector(".progress-bar > span")).toHaveStyle({ width: "25%" });
});

test("aria-live sits on the step line only", () => {
  const { container } = render(<NowRunning running={running()} />);
  const live = container.querySelectorAll("[aria-live]");
  expect(live).toHaveLength(1);
  expect(live[0]).toHaveTextContent("Looking up references");
  expect(live[0]).not.toHaveTextContent("Reference 3 of 40");
  expect(screen.getByText(/Reference 3 of 40/).closest("[aria-live]")).toBeNull();
});

test("a paper without a DOI is plain text, and no paper or counts are fine", () => {
  const { rerender } = render(<NowRunning running={running({ paper: { source_id: "p", title: "No DOI", doi: null } })} />);
  expect(screen.getByText("No DOI").closest("a")).toBeNull();
  rerender(<NowRunning running={running({ paper: null, position: null, total: null })} />);
  const card = screen.getByRole("region");
  expect(card).not.toHaveTextContent("paper ");
  expect(card.querySelector(".progress-bar")).toBeNull();
});

test("step labels cover known codes, unknown codes and the starting state", () => {
  expect(stepLabel("delivering")).toBe("Writing the notification (email is off)");
  expect(stepLabel("saving_references")).toBe("Saving references");
  expect(stepLabel("mystery")).toBe("mystery");
  render(<NowRunning running={running({ step: null, detail: null, updated_at: null })} />);
  expect(screen.getByText("Starting…")).toBeInTheDocument();
});

test("no update for over 2 minutes is a visible warning", () => {
  render(<NowRunning running={running({ updated_at: ago(3 * 60_000 + 5_000) })} />);
  expect(screen.getByText(/No update for 3 min/)).toBeInTheDocument();
  expect(screen.queryByText(/^Updated/)).toBeNull();
});

const lastRun = (over: Partial<LastRun> = {}): LastRun => ({
  stage: "enrich",
  finished_at: ago(5 * 60_000),
  items_processed: 12,
  errors_count: 0,
  stopped_early: false,
  stop_reason: null,
  title: null,
  hint: null,
  detail: null,
  ...over,
});

test("a clean run is one compact row without a warning", () => {
  render(<LastRuns runs={[lastRun()]} />);
  const row = screen.getByRole("listitem");
  expect(row).toHaveTextContent("Enrich");
  expect(row).toHaveTextContent("finished 5 min ago");
  expect(row).toHaveTextContent("12 items");
  expect(row).toHaveTextContent("0 errors");
  expect(screen.queryByText("Technical detail")).toBeNull();
});

test("a stopped run shows the explanation, hint and a detail toggle", () => {
  render(
    <LastRuns
      runs={[
        lastRun({
          stopped_early: true,
          errors_count: 1,
          stop_reason: "lookup_unavailable",
          title: "Crossref/OpenAlex lookups failed.",
          hint: "OpenAlex daily limit used up: set ENRICHMENT__OPENALEX_API_KEY or wait until it resets.",
          detail: "429 Too Many Requests",
        }),
      ]}
    />,
  );
  expect(screen.getByText("Crossref/OpenAlex lookups failed.")).toBeInTheDocument();
  expect(screen.getByText(/OpenAlex daily limit used up/)).toBeInTheDocument();
  const details = screen.getByText("Technical detail").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  fireEvent.click(screen.getByText("Technical detail"));
  expect(details).toHaveAttribute("open");
  expect(details).toHaveTextContent("lookup_unavailable");
  expect(details).toHaveTextContent("429 Too Many Requests");
});

test("a run with errors but no stop shows a warning that points to Problems", () => {
  render(<LastRuns runs={[lastRun({ errors_count: 2 })]} />);
  expect(screen.getByText("Finished with errors")).toBeInTheDocument();
  expect(screen.getByText("See Problems.")).toBeInTheDocument();
});

test("no runs renders nothing", () => {
  const { container } = render(<LastRuns runs={[]} />);
  expect(container).toBeEmptyDOMElement();
});

test("a problem with a title shows title, hint, tries and a collapsed detail", () => {
  const paper = {
    source_id: "p1",
    title: "Paper 1",
    doi: null,
    published_at: null,
    references: 0,
    findings: 0,
    error: {
      stage: "enrich",
      reason: "ReadTimeout",
      attempts: 3,
      last_at: ago(2 * 3600_000),
      kind: "failed",
      message: "timed out after 30s",
      title: "The server took too long to answer.",
      hint: "Usually temporary; retry later.",
    },
  } as Paper;
  render(<PaperTable rows={[paper]} actions={false} />);
  const cell = screen.getByText("The server took too long to answer.").closest("td")!;
  expect(within(cell).getByText("Usually temporary; retry later.")).toBeInTheDocument();
  expect(cell).toHaveTextContent("Enrich · 3 tries · 2 h ago");
  const details = within(cell).getByText("Technical detail").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  expect(details).toHaveTextContent("ReadTimeout");
  expect(details).toHaveTextContent("timed out after 30s");
});

test("a skipped problem is not tinted as a failure", () => {
  const paper = {
    source_id: "p2",
    title: "Paper 2",
    doi: null,
    published_at: null,
    references: 0,
    findings: 0,
    error: { stage: "parse", reason: "no_file", attempts: 1, last_at: ago(60_000), kind: "skipped", title: "The preprint has no file on OSF." },
  } as Paper;
  render(<PaperTable rows={[paper]} actions={false} />);
  const cell = screen.getByText("The preprint has no file on OSF.").closest("td")!;
  expect(cell).toHaveClass("is-skipped");
  expect(cell).toHaveTextContent("Parse · 1 try");
});

test("between stages the card says Starting and an old first report is not hidden", () => {
  render(<NowRunning running={running({ stage: null, step: null, detail: null, position: null, total: null, updated_at: null, paper: null })} />);
  expect(screen.getByRole("region", { name: "Now running" })).toBeInTheDocument();
  expect(screen.getByText("Starting…")).toBeInTheDocument();
});

test("a stage stuck before its first report goes stale from its start time", () => {
  render(<NowRunning running={running({ step: null, detail: null, updated_at: null, started_at: ago(5 * 60_000) })} />);
  expect(screen.getByText(/No update for 5 min/)).toBeInTheDocument();
});

test("an older server without the running key renders nothing", () => {
  const { container } = render(<NowRunning running={undefined} />);
  expect(container).toBeEmptyDOMElement();
});
