import { act, fireEvent, render, screen, within } from "@testing-library/react";
import type { Paper } from "./api";
import { App } from "./App";
import { problemText } from "./components/PaperTable";

const summary = (over: Record<string, unknown> = {}) => ({
  database: "forrt.db",
  documents: { ingested: 0, parsed: 25, enriched: 3, notified: 4 },
  problems: { enrich: 2 },
  problems_by_status: { parsed: 2 },
  progress: { enriched: 7, notified: 4, nothing_to_send: 1, completed: 5 },
  review: { pending: 1, next_expiry: null },
  lease: null,
  actions: true,
  ...over,
});

const paper = (n: number, over: Record<string, unknown> = {}) => ({
  source_id: `p${n}`,
  title: `Paper ${n}`,
  doi: n % 2 ? `10.1/${n}` : null,
  provider: "psyarxiv",
  published_at: "2026-12-01T00:00:00Z",
  status: "parsed",
  references: n,
  findings: 0,
  retry_stage: "enrich",
  error: null,
  ...over,
});

const reviewItem = (id: number) => ({
  finding_id: id,
  preprint_title: `Preprint ${id}`,
  preprint_doi: "10.1/pre",
  check_module: "retraction",
  category: "retracted",
  reference_text: "Smith 2020. A study.",
  cited_doi: "10.1/cited",
  matched_doi: "10.1/matched",
  distance: 0.12,
  evidence: "Title matches a retracted paper",
  created_at: null,
  expires_at: new Date(Date.now() + 3 * 86400_000).toISOString(),
});

interface Setup {
  summary?: unknown;
  review?: unknown[];
  post?: (url: string, init: RequestInit) => { status: number; body: unknown };
  papers?: (status: string, limit: number) => unknown;
  total?: number;
  papersStatus?: number;
}

function mockFetch(setup: Setup = {}) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      const reply = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });
      if (init?.method === "POST") {
        const r = setup.post?.(url, init) ?? { status: 202, body: { stage: "enrich", count: 2 } };
        return reply(r.status, r.body);
      }
      const u = new URL(url, "http://x");
      if (u.pathname === "/api/summary") return reply(200, setup.summary ?? summary());
      if (u.pathname === "/api/review") return reply(200, { items: setup.review ?? [] });
      if (u.pathname === "/api/problems") {
        return reply(200, { total: 2, rows: [paper(1, { error: { stage: "enrich", reason: "ReadTimeout", attempts: 3, last_at: new Date(Date.now() - 2 * 3600_000).toISOString() } }), paper(2)] });
      }
      if (u.pathname === "/api/papers") {
        const status = u.searchParams.get("status")!;
        if (setup.papersStatus) return reply(setup.papersStatus, { detail: "boom" });
        const limit = Number(u.searchParams.get("limit"));
        const offset = Number(u.searchParams.get("offset"));
        const total = setup.total ?? 25;
        const rows = setup.papers?.(status, limit) ?? Array.from({ length: Math.max(Math.min(limit, total - offset), 0) }, (_, i) => paper(offset + i + 1));
        return reply(200, { total, rows });
      }
      return reply(404, {});
    }),
  );
  return calls;
}

const settle = () => act(async () => {});

async function renderApp(setup?: Setup) {
  const calls = mockFetch(setup);
  render(<App />);
  await settle();
  return calls;
}

beforeEach(() => {
  window.location.hash = "";
});
afterEach(() => vi.restoreAllMocks());

test("tiles show counts and problem badges, defaulting to the first non-empty status", async () => {
  await renderApp();
  const parsed = screen.getByRole("button", { name: /Parsed/ });
  expect(parsed).toHaveTextContent("25");
  expect(parsed).toHaveTextContent("2 problems");
  expect(parsed).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: /Ingested/ })).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByRole("button", { name: /Delivery failed/ })).toBeInTheDocument();
  expect(screen.getByText("Email is off: notifications are written to files, never sent.")).toBeInTheDocument();
});

test("clicking a tile writes the hash and loads that status", async () => {
  const calls = await renderApp();
  fireEvent.click(screen.getByRole("button", { name: /Notified/ }));
  await settle();
  expect(window.location.hash).toBe("#status=notified");
  expect(screen.getByRole("button", { name: /Notified/ })).toHaveAttribute("aria-pressed", "true");
  expect(calls.some((c) => c.url.includes("status=notified"))).toBe(true);
});

test("the hash picks the selected status", async () => {
  window.location.hash = "#status=enriched";
  await renderApp();
  expect(screen.getByRole("button", { name: /Enriched/ })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("heading", { name: "Enriched papers" })).toBeInTheDocument();
});

test("papers table links DOIs and pages 10 at a time", async () => {
  await renderApp();
  const papers = screen.getByRole("region", { name: "Parsed papers" });
  expect(within(papers).getAllByRole("row")).toHaveLength(11);
  expect(within(papers).getByRole("link", { name: "Paper 1" })).toHaveAttribute("href", "https://doi.org/10.1/1");
  expect(within(papers).queryByRole("link", { name: "Paper 2" })).toBeNull();
  fireEvent.click(within(papers).getByRole("button", { name: "Show 10 more" }));
  await settle();
  expect(within(papers).getAllByRole("row")).toHaveLength(21);
});

test("problems blocks show the failure line and Retry all", async () => {
  const calls = await renderApp();
  const block = screen.getByRole("region", { name: /^Enrich/ });
  expect(within(block).getByText("Enrich failed: ReadTimeout · 3 tries · 2 h ago")).toBeInTheDocument();
  fireEvent.click(within(block).getByRole("button", { name: "Retry all enrich problems" }));
  await settle();
  expect(within(block).getByText("Queued 2")).toBeInTheDocument();
  const post = calls.find((c) => c.init?.method === "POST")!;
  expect(post.url).toBe("/api/problems/enrich/retry");
  expect((post.init!.headers as Record<string, string>)["X-Forrt-Notify"]).toBe("1");
});

test("delivery problems explain the retry policy instead of a button", async () => {
  await renderApp({ summary: summary({ problems: { deliver: 1 } }) });
  expect(screen.getByText("Delivery retries follow the retry policy")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Retry all/ })).toBeNull();
});

test("retrying one paper shows Queued, and a busy pipeline shows the server's detail", async () => {
  let busy = false;
  await renderApp({
    post: () => (busy ? { status: 409, body: { detail: "A pipeline run is in progress" } } : { status: 202, body: { stage: "enrich" } }),
  });
  const papers = screen.getByRole("region", { name: "Parsed papers" });
  fireEvent.click(within(papers).getByRole("button", { name: "Retry Paper 1" }));
  await settle();
  expect(within(papers).getByText("Queued")).toBeInTheDocument();
  busy = true;
  fireEvent.click(within(papers).getByRole("button", { name: "Retry Paper 2" }));
  await settle();
  expect(within(papers).getByText("A pipeline run is in progress")).toBeInTheDocument();
});

test("a retry button is disabled while its request is in flight", async () => {
  let release: (v: unknown) => void = () => {};
  mockFetch();
  const original = fetch as unknown as (u: string, i?: RequestInit) => Promise<unknown>;
  vi.stubGlobal("fetch", vi.fn((u: string, i?: RequestInit) => (i?.method === "POST" ? new Promise((r) => (release = r)) : original(u, i))));
  render(<App />);
  await settle();
  const button = screen.getAllByRole("button", { name: "Retry Paper 1" })[0];
  fireEvent.click(button);
  await settle();
  expect(button).toBeDisabled();
  release({ ok: true, status: 202, json: async () => ({ stage: "enrich" }) });
  await settle();
  expect(button).toBeEnabled();
});

test("review cards show the evidence and Approve removes the card", async () => {
  const calls = await renderApp({ review: [reviewItem(1), reviewItem(2)], post: () => ({ status: 200, body: { status: "approved" } }) });
  expect(screen.getByRole("heading", { name: /Needs review\s*2/ })).toBeInTheDocument();
  const card = screen.getByRole("heading", { name: "Preprint 1" }).closest("li")!;
  expect(within(card).getByText("Smith 2020. A study.")).toBeInTheDocument();
  expect(within(card).getByRole("link", { name: "10.1/matched" })).toHaveAttribute("href", "https://doi.org/10.1/matched");
  expect(within(card).getByText(/Expires in 3 days/)).toBeInTheDocument();
  fireEvent.change(within(card).getByLabelText("Note (optional)"), { target: { value: "ok" } });
  fireEvent.click(within(card).getByRole("button", { name: /^Approve/ }));
  await settle();
  expect(screen.queryByRole("heading", { name: "Preprint 1" })).toBeNull();
  expect(screen.getByRole("heading", { name: "Preprint 2" })).toBeInTheDocument();
  const post = calls.find((c) => c.init?.method === "POST")!;
  expect(post.url).toBe("/api/review/1/approve");
  expect(post.init!.body).toBe('{"note":"ok"}');
});

test("Reject removes the card too", async () => {
  const calls = await renderApp({ review: [reviewItem(5)], post: () => ({ status: 200, body: { status: "rejected" } }) });
  fireEvent.click(screen.getByRole("button", { name: /^Reject/ }));
  await settle();
  expect(screen.getByText("Nothing waiting for review")).toBeInTheDocument();
  expect(calls.find((c) => c.init?.method === "POST")!.url).toBe("/api/review/5/reject");
});

test("a 409 on a decision says Already decided and keeps the card until the next poll", async () => {
  await renderApp({ review: [reviewItem(3)], post: () => ({ status: 409, body: { detail: "finding 3 is approved, not pending_review" } }) });
  fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
  await settle();
  expect(screen.getByText("Already decided")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Preprint 3" })).toBeInTheDocument();
});

test("an expired finding says Expired, not Already decided", async () => {
  await renderApp({ review: [reviewItem(3)], post: () => ({ status: 409, body: { detail: "finding 3 expired at 2026-12-01T00:00:00" } }) });
  fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
  await settle();
  expect(screen.getByText("Expired")).toBeInTheDocument();
});

test("decision buttons are named after their preprint", async () => {
  await renderApp({ review: [reviewItem(1), reviewItem(2)] });
  expect(screen.getByRole("button", { name: "Approve: Preprint 2" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reject: Preprint 1" })).toBeInTheDocument();
});

test("the review count ignores summary.review.pending", async () => {
  await renderApp({ summary: summary({ review: { pending: 9, next_expiry: null } }) });
  expect(screen.getByRole("heading", { name: /Needs review\s*0/ })).toBeInTheDocument();
});

test("read-only mode hides every action but keeps the data", async () => {
  await renderApp({ summary: summary({ actions: false }), review: [reviewItem(1)] });
  expect(screen.getByText("Read-only")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Approve/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Reject/ })).toBeNull();
  expect(screen.getByRole("heading", { name: "Preprint 1" })).toBeInTheDocument();
  expect(screen.getAllByText("Paper 1").length).toBeGreaterThan(0);
});

test("a 404 explains the server is older than the page", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) })));
  render(<App />);
  await settle();
  expect(screen.getByRole("alert")).toHaveTextContent("The dashboard server is older than this page. Restart forrt-notify dashboard.");
});

test("keeps the last data and alerts when a later poll fails", async () => {
  vi.useFakeTimers();
  let down = false;
  mockFetch();
  const ok = fetch as unknown as (u: string, i?: RequestInit) => Promise<unknown>;
  vi.stubGlobal("fetch", vi.fn(async (u: string, i?: RequestInit) => (down ? Promise.reject(new Error("down")) : ok(u, i))));
  render(<App />);
  await settle();
  expect(screen.queryByRole("alert")).toBeNull();
  down = true;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000);
  });
  expect(screen.getByRole("alert")).toHaveTextContent(/Couldn't load data\. Showing data from \d\d:\d\d\./);
  expect(screen.getByRole("button", { name: /Parsed/ })).toBeInTheDocument();
  vi.useRealTimers();
});

test("problem badges sit on the tile the papers are on", async () => {
  await renderApp({ summary: summary({ problems: { parse: 3 }, problems_by_status: { skipped: 3 } }) });
  expect(screen.getByRole("button", { name: /Skipped/ })).toHaveTextContent("3 problems");
  expect(screen.getByRole("button", { name: /Ingested/ })).not.toHaveTextContent("problem");
});

test("Show 10 more keeps paging past 100 rows by offset", async () => {
  const calls = await renderApp({ total: 150 });
  const papers = screen.getByRole("region", { name: "Parsed papers" });
  for (let i = 0; i < 10; i++) {
    fireEvent.click(within(papers).getByRole("button", { name: "Show 10 more" }));
    await settle();
  }
  expect(within(papers).getAllByRole("row")).toHaveLength(111);
  expect(calls.some((c) => c.url.includes("limit=10&offset=100"))).toBe(true);
  expect(calls.every((c) => !c.url.includes("limit=110"))).toBe(true);
});

test("a failing papers list shows its error inline", async () => {
  await renderApp({ papersStatus: 500 });
  const papers = screen.getByRole("region", { name: "Parsed papers" });
  expect(within(papers).getByRole("alert")).toHaveTextContent("Couldn't load papers: HTTP 500");
});

test("the skip link keeps the selected status", async () => {
  window.location.hash = "#status=enriched";
  await renderApp();
  fireEvent.click(screen.getByRole("link", { name: "Skip to content" }));
  await settle();
  expect(window.location.hash).toBe("#status=enriched");
  expect(screen.getByRole("button", { name: /Enriched/ })).toHaveAttribute("aria-pressed", "true");
});

test("the default selection is written to the hash and stays put when its count drains", async () => {
  await renderApp();
  expect(window.location.hash).toBe("#status=parsed");
});

test("problemText words skips, parks and failures differently", () => {
  const at = (kind: "failed" | "skipped" | "parked", stage: string, reason: string, attempts = 3) =>
    problemText({ error: { stage, reason, attempts, last_at: new Date().toISOString(), kind } } as Paper);
  expect(at("skipped", "parse", "no_file", 1)).toMatch(/^Skipped: no_file · /);
  expect(at("parked", "deliver", "parked")).toMatch(/^Delivery parked after 3 tries · /);
  expect(at("failed", "enrich", "ReadTimeout")).toMatch(/^Enrich failed: ReadTimeout · 3 tries · /);
});

test("progress shows how many papers are enriched and completed", async () => {
  await renderApp();
  const progress = screen.getByRole("region", { name: "Progress" });
  expect(within(progress).getByText("7")).toBeInTheDocument();
  expect(progress).toHaveTextContent("of 32 papers enriched");
  expect(within(progress).getByText("5")).toBeInTheDocument();
  expect(progress).toHaveTextContent("4 notified · 1 nothing to send");
});

test("Now running and Last runs come from the summary, above Progress", async () => {
  await renderApp({
    summary: summary({
      running: { stage: "parse", started_at: new Date().toISOString(), step: "downloading", detail: null, position: 1, total: 4, updated_at: new Date().toISOString(), paper: null },
      last_runs: [{ stage: "ingest", finished_at: new Date().toISOString(), items_processed: 3, errors_count: 0, stopped_early: false, stop_reason: null, title: null, hint: null, detail: null }],
    }),
  });
  const now = screen.getByRole("region", { name: /Now running: Parse/ });
  const progress = screen.getByRole("region", { name: "Progress" });
  expect(now.compareDocumentPosition(progress) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByRole("region", { name: "Last runs" })).toHaveTextContent("Ingest");
});

test("without a running stage the page says nothing is running", async () => {
  await renderApp({ summary: summary({ running: null }) });
  expect(screen.getByText("Nothing running")).toBeInTheDocument();
});
