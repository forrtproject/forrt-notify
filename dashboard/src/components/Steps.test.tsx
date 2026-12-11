import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Steps } from "./Steps";

vi.mock("./Chart", () => ({ Chart: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }));

const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
const run = { id: 1, stage: "parse", source: null, started_at: "2026-12-10T10:00:00Z", finished_at: null, duration_seconds: null, items_processed: 9, errors_count: 1, stopped_early: null, meta: {} };

const rows = (from: number, n: number) => Array.from({ length: n }, (_, i) => [`Paper ${from + i}`, 1, "2026-12-10T10:00:00Z"]);
const page = (total: number, offset: number, n: number) => ({
  step: "parse",
  total,
  columns: ["Title", "References", "Parsed"],
  rows: rows(offset, n),
});

function mockApi(total: number) {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.startsWith("/api/runs")) return ok({ runs: [run] });
    const offset = Number(new URL(url, "http://x").searchParams.get("offset"));
    return ok(page(total, offset, Math.min(10, total - offset)));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.restoreAllMocks());

test("fetches runs and items for the chosen step", async () => {
  const fetchMock = mockApi(25);
  render(<Steps />);
  await screen.findByText("Paper 0");
  expect(fetchMock).toHaveBeenCalledWith("/api/runs?stage=parse&limit=50");
  expect(fetchMock).toHaveBeenCalledWith("/api/steps/parse?limit=10&offset=0");

  fireEvent.click(screen.getByRole("button", { name: "Gate" }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/runs?stage=gate&limit=50"));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/steps/gate?limit=10&offset=0"));
  expect(screen.getByRole("button", { name: "Gate" })).toHaveAttribute("aria-pressed", "true");
});

test("shows the overall success rate for the step", async () => {
  mockApi(3);
  render(<Steps />);
  expect(await screen.findByText("90%")).toBeInTheDocument();
});

test("Show 10 more requests the next offset and appends rows", async () => {
  const fetchMock = mockApi(25);
  render(<Steps />);
  await screen.findByText("Showing 10 of 25");
  fireEvent.click(screen.getByRole("button", { name: "Show 10 more" }));
  await screen.findByText("Showing 20 of 25");
  expect(fetchMock).toHaveBeenCalledWith("/api/steps/parse?limit=10&offset=10");
  expect(screen.getByText("Paper 0")).toBeInTheDocument();
  expect(screen.getByText("Paper 19")).toBeInTheDocument();
});

test("hides the button once every row is shown", async () => {
  mockApi(10);
  render(<Steps />);
  await screen.findByText("Showing 10 of 10");
  expect(screen.queryByRole("button", { name: "Show 10 more" })).toBeNull();
});

test("says so when a step has no rows", async () => {
  mockApi(0);
  render(<Steps />);
  expect(await screen.findByText("Nothing yet for this step.")).toBeInTheDocument();
});
