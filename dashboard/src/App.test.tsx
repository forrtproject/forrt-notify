import { act, render, screen } from "@testing-library/react";
import { App } from "./App";

const summary = {
  database: "forrt.db",
  generated_at: "2026-12-10T10:00:00Z",
  documents: {},
  findings: [],
  review: { pending: 0, next_expiry: null },
  notifications: {},
  lease: null,
};

const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test("keeps the last data and shows an alert when a poll fails", async () => {
  vi.useFakeTimers();
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(ok(summary))
    .mockResolvedValueOnce(ok({ runs: [] }))
    .mockRejectedValue(new Error("down"));
  vi.stubGlobal("fetch", fetchMock);

  render(<App />);
  await act(async () => {});
  expect(screen.getByText("forrt.db")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();

  await act(async () => {
    await vi.advanceTimersByTimeAsync(5000);
  });
  expect(screen.getByRole("alert")).toHaveTextContent(/Couldn't load data\. Showing data from \d\d:\d\d\./);
  expect(screen.getByText("forrt.db")).toBeInTheDocument();
});

test("says no data yet when the first load fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("down")));
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load data yet.");
});
