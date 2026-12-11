import { fireEvent, render, screen, within } from "@testing-library/react";
import type { Paper, Running } from "../api";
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

test("nothing running renders nothing", () => {
  const { container } = render(<NowRunning running={null} />);
  expect(container).toBeEmptyDOMElement();
});

test("the card shows start, step, detail, link and freshness, but not what the stage card shows", () => {
  render(<NowRunning running={running()} />);
  const card = screen.getByRole("region", { name: "Now running" });
  expect(card).toHaveTextContent("Started 5 min ago");
  expect(card).not.toHaveTextContent("paper 2 of 8");
  expect(within(card).getByRole("link", { name: "A preprint" })).toHaveAttribute("href", "https://doi.org/10.1/abc");
  expect(card).toHaveTextContent("Looking up references");
  expect(card).toHaveTextContent("Reference 3 of 40: Smith 2020");
  expect(card).toHaveTextContent("Updated 4 s ago");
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
