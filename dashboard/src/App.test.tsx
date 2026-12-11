import { act, render, screen } from "@testing-library/react";
import { App } from "./App";

vi.mock("./components/Chart", () => ({ Chart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }));

const summary = {
  database: "forrt.db",
  generated_at: "2026-12-10T10:00:00Z",
  documents: {},
  findings: [],
  review: { pending: 0, next_expiry: null },
  notifications: {},
  lease: null,
};

const activity = { days: [{ date: "2026-12-10", statuses: { ingested: 2 } }], providers: { psyarxiv: 2 } };

const stepPage = { step: "parse", total: 0, columns: ["Title"], rows: [] };

const respond = (body: unknown, runs: unknown = { runs: [] }) => async (url: string) =>
  ok(
    url.includes("/api/runs")
      ? runs
      : url.includes("/api/steps")
        ? stepPage
        : url.includes("/api/activity")
          ? activity
          : body,
  );

const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test("keeps the last data and shows an alert when a poll fails", async () => {
  vi.useFakeTimers();
  let down = false;
  const fetchMock = vi.fn(async (url: string) => {
    if (down) throw new Error("down");
    return respond(summary)(url);
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<App />);
  await act(async () => {});
  expect(screen.getByText("forrt.db")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();

  down = true;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000);
  });
  expect(screen.getByRole("alert")).toHaveTextContent(/Couldn't load data\. Showing data from \d\d:\d\d\./);
  expect(screen.getByText("forrt.db")).toBeInTheDocument();
});

test("says no data yet when the first load fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("down")));
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't load data yet.");
});

test("renders the answer-first sections from the summary", async () => {
  const data = {
    ...summary,
    documents: { ingested: 3, notified: 1 },
    review: { pending: 2, next_expiry: null },
  };
  vi.stubGlobal("fetch", vi.fn().mockImplementation(respond(data)));
  render(<App />);
  expect(await screen.findByText("3 of 4 documents are waiting to be parsed.")).toBeInTheDocument();
  expect(screen.getByText("2 findings pending")).toBeInTheDocument();
  expect(screen.getByText("Dry run: notifications are written to files, never emailed.")).toBeInTheDocument();
  expect(screen.getByRole("navigation", { name: "On this page" })).toBeInTheDocument();
});

test("shows the full layout with skeletons before any data arrives", () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise(() => {})));
  const { container } = render(<App />);
  expect(container.querySelectorAll(".skeleton").length).toBeGreaterThanOrEqual(10);
  const links = screen.getAllByRole("link").filter((a) => a.getAttribute("href")?.startsWith("#") && a.closest("nav"));
  expect(links.map((a) => a.textContent)).toHaveLength(8);
  expect(screen.getByText("Where are the documents?")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("keeps the same rail items once data arrives", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(respond(summary)));
  render(<App />);
  const nav = screen.getByRole("navigation", { name: "On this page" });
  const before = nav.querySelectorAll("li").length;
  await screen.findByText("forrt.db");
  expect(nav.querySelectorAll("li")).toHaveLength(before);
  expect(before).toBe(8);
});

test("tells you to restart when the server lacks an endpoint", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.includes("/api/activity") ? { ok: false, status: 404, json: async () => ({}) } : respond(summary)(url),
    ),
  );
  render(<App />);
  await act(async () => {});
  expect(screen.getByRole("alert")).toHaveTextContent("Restart forrt-notify dashboard");
});
