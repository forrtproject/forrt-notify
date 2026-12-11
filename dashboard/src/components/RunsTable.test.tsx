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
  meta: { stop_reason: "time_budget" },
};

const unfinished: Run = { ...run, finished_at: null, stopped_early: null, errors_count: 0 };

test("shows errors and the stopped-early reason", () => {
  render(<RunsTable runs={[run]} running={false} />);
  expect(screen.getByText("2")).toBeInTheDocument();
  expect(screen.getByText(/Stopped early/)).toHaveTextContent("Stopped early: time budget");
});

test("marks unfinished runs as running while the lease is held", () => {
  render(<RunsTable runs={[unfinished]} running={true} />);
  expect(screen.getByText("Running")).toBeInTheDocument();
});

test("marks unfinished runs as unfinished when nothing is running", () => {
  render(<RunsTable runs={[unfinished]} running={false} />);
  expect(screen.getByText("Unfinished")).toBeInTheDocument();
});

test("says so when there are no runs", () => {
  render(<RunsTable runs={[]} running={false} />);
  expect(screen.getByText("No runs yet")).toBeInTheDocument();
});
