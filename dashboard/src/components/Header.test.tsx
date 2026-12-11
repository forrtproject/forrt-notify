import { render, screen } from "@testing-library/react";
import { Header } from "./Header";

const now = new Date();

test("shows Idle without a lease", () => {
  render(<Header database="db.sqlite" lease={null} updatedAt={now} />);
  expect(screen.getByText("Idle")).toBeInTheDocument();
  expect(screen.getByText("FORRT Notify pipeline")).toBeInTheDocument();
  expect(screen.getByText("db.sqlite")).toBeInTheDocument();
});

test("shows Unknown before any data has loaded", () => {
  render(<Header database="" lease={undefined} updatedAt={null} />);
  expect(screen.getByText("Unknown")).toBeInTheDocument();
  expect(screen.queryByText("Idle")).toBeNull();
});

test("shows the holder when a lease is held", () => {
  const lease = {
    holder: "run-all-abc",
    started_at: "2026-12-10T10:00:00Z",
    expires_at: "2026-12-10T11:00:00Z",
  };
  render(<Header database="db.sqlite" lease={lease} updatedAt={now} />);
  expect(screen.getByText(/Running · run-all-abc · until \d\d:\d\d/)).toBeInTheDocument();
  expect(screen.getByText(/Updated just now/)).toBeInTheDocument();
});
