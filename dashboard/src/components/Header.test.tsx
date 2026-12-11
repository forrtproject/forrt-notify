import { render, screen } from "@testing-library/react";
import { Header } from "./Header";

const now = new Date();

test("shows Idle without a lease", () => {
  render(<Header lease={null} updatedAt={now} />);
  expect(screen.getByText("Idle")).toBeInTheDocument();
});

test("shows Unknown before any data has loaded", () => {
  render(<Header lease={undefined} updatedAt={null} />);
  expect(screen.getByText("Unknown")).toBeInTheDocument();
  expect(screen.queryByText("Idle")).toBeNull();
});

test("shows the holder when a lease is held", () => {
  const lease = {
    holder: "run-all-abc",
    started_at: "2026-12-10T10:00:00Z",
    expires_at: "2026-12-10T11:00:00Z",
  };
  render(<Header lease={lease} updatedAt={now} />);
  expect(screen.getByText(/Running · run-all-abc · until \d\d:\d\d/)).toBeInTheDocument();
  expect(screen.getByText(/Updated just now/)).toBeInTheDocument();
});

test("shows Read-only only when actions are off", () => {
  const { rerender } = render(<Header lease={null} updatedAt={now} actions />);
  expect(screen.queryByText("Read-only")).toBeNull();
  rerender(<Header lease={null} updatedAt={now} actions={false} />);
  expect(screen.getByText("Read-only")).toBeInTheDocument();
});

test("the email-off chip is in the header with the full sentence as its title", () => {
  render(<Header lease={null} updatedAt={now} />);
  const chip = screen.getByText("Email off · dry run");
  expect(chip).toHaveAttribute("title", "Email is off: notifications are written to files, never sent.");
});
