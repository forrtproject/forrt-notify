import { render, screen } from "@testing-library/react";
import type { Run } from "../api";
import { RunsTable } from "./RunsTable";

const run: Run = {
  id: 1,
  stage: "ingest",
  source: null,
  started_at: "2026-12-10T10:00:00Z",
  finished_at: "2026-12-10T10:01:00Z",
  duration_seconds: 60,
  items_processed: 7,
  errors_count: 2,
  stopped_early: true,
  meta: { reason: "budget" },
};

test("shows errors and the stopped-early note", () => {
  render(<RunsTable runs={[run]} />);
  expect(screen.getByText("2")).toBeInTheDocument();
  expect(screen.getByText(/Stopped early/)).toHaveTextContent("budget");
});

test("marks unfinished runs as running", () => {
  render(<RunsTable runs={[{ ...run, finished_at: null, stopped_early: null, errors_count: 0 }]} />);
  expect(screen.getByText("Running")).toBeInTheDocument();
});

test("says so when there are no runs", () => {
  render(<RunsTable runs={[]} />);
  expect(screen.getByText("No runs yet")).toBeInTheDocument();
});
