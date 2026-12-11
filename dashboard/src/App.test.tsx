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

const run = (over: Record<string, unknown> = {}) => ({
  stage: "enrich",
  finished_at: new Date(Date.now() - 5 * 60_000).toISOString(),
  items_processed: 12,
  errors_count: 0,
  stopped_early: false,
  stop_reason: null,
  title: null,
  hint: null,
  detail: null,
  ...over,
});

const stageCard = (name: string) => screen.getByRole("heading", { level: 3, name }).closest("li")!;
const queue = (stage: string, count: number) =>
  screen.getByRole("button", { name: `${stage} queue, ${count} ${count === 1 ? "paper" : "papers"}` });

test("the first non-empty queue is selected by default and written to the hash", async () => {
  await renderApp();
  expect(queue("Enrich", 25)).toHaveAttribute("aria-pressed", "true");
  expect(queue("Parse", 0)).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByRole("heading", { name: "Enrich queue · 25 papers" })).toBeInTheDocument();
  expect(window.location.hash).toBe("#status=parsed");
});

test("a stage card shows its description, queue count, last run and problems", async () => {
  await renderApp({ summary: summary({ last_runs: [run()] }) });
  const card = stageCard("Enrich");
  expect(card).toHaveTextContent("Resolve reference DOIs via Crossref and OpenAlex");
  expect(within(card).getByRole("button", { name: "Enrich queue, 25 papers" })).toHaveTextContent("Queue");
  expect(card).toHaveTextContent("Last run 5 min ago · 12 done");
  expect(within(card).getByRole("link", { name: "2 problems" })).toHaveAttribute("href", "#problems-enrich");
  expect(stageCard("Parse")).toHaveTextContent("Not run yet");
  expect(stageCard("Ingest")).toHaveTextContent("Source: OSF");
  expect(within(stageCard("Ingest")).queryByRole("button")).toBeNull();
});

test("clicking a queue selects it: pressed, heading and hash change", async () => {
  const calls = await renderApp();
  fireEvent.click(queue("Check", 3));
  await settle();
  expect(window.location.hash).toBe("#status=enriched");
  expect(queue("Check", 3)).toHaveAttribute("aria-pressed", "true");
  expect(queue("Enrich", 25)).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByRole("heading", { name: "Check queue · 3 papers" })).toBeInTheDocument();
  expect(calls.some((c) => c.url.includes("status=enriched"))).toBe(true);
});

const gatedSummary = (over: Record<string, unknown> = {}) =>
  summary({
    documents: { parsed: 5, gated: 4, notified: 2, skipped: 1 },
    progress: { enriched: 7, notified: 2, nothing_to_send: 3, completed: 5 },
    problems_by_status: { skipped: 1 },
    ...over,
  });

test("the deliver queue uses ready and the Done tile uses done", async () => {
  const calls = await renderApp({ summary: gatedSummary() });
  fireEvent.click(queue("Deliver", 1));
  await settle();
  expect(window.location.hash).toBe("#status=ready");
  expect(calls.some((c) => c.url.includes("status=ready"))).toBe(true);
  expect(screen.getByRole("heading", { name: "Deliver queue · 1 paper" })).toBeInTheDocument();
  const outcomes = screen.getByRole("region", { name: "Finished and stopped" });
  const done = within(outcomes).getByRole("button", { name: /^Done/ });
  expect(done).toHaveTextContent("5 papers");
  expect(done).toHaveTextContent("2 notified · 3 nothing to send");
  fireEvent.click(done);
  await settle();
  expect(window.location.hash).toBe("#status=done");
  expect(done).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("heading", { name: "Done · 5 papers" })).toBeInTheDocument();
  expect(calls.some((c) => c.url.includes("status=done"))).toBe(true);
});

test("outcome tiles carry their problem counts", async () => {
  await renderApp({ summary: gatedSummary() });
  const outcomes = screen.getByRole("region", { name: "Finished and stopped" });
  expect(within(outcomes).getByRole("button", { name: /^Skipped/ })).toHaveTextContent("1 problem");
  expect(within(outcomes).getByRole("button", { name: /^Unsupported/ })).not.toHaveTextContent("problem");
  expect(within(outcomes).getByRole("button", { name: /^Delivery failed/ })).toBeInTheDocument();
});

test("a last run that stopped early shows title, hint and technical detail", async () => {
  await renderApp({
    summary: summary({
      last_runs: [
        run({ stopped_early: true, errors_count: 1, stop_reason: "lookup_unavailable", title: "Crossref/OpenAlex lookups failed.", hint: "OpenAlex daily limit used up.", detail: "429 Too Many Requests" }),
      ],
    }),
  });
  const card = stageCard("Enrich");
  expect(card).toHaveTextContent("Crossref/OpenAlex lookups failed.");
  expect(card).toHaveTextContent("OpenAlex daily limit used up.");
  const details = within(card).getByText("Technical detail").closest("details")!;
  expect(details).not.toHaveAttribute("open");
  expect(details).toHaveTextContent("lookup_unavailable");
  expect(details).toHaveTextContent("429 Too Many Requests");
});

test("a run with errors but no stop points to Problems", async () => {
  await renderApp({ summary: summary({ last_runs: [run({ errors_count: 2 })] }) });
  expect(stageCard("Enrich")).toHaveTextContent("Finished with errors");
  expect(stageCard("Enrich")).toHaveTextContent("See Problems.");
});

test("the running stage is marked as the current step with its position", async () => {
  await renderApp({
    summary: summary({
      running: { stage: "enrich", started_at: new Date().toISOString(), step: "looking_up", detail: null, position: 2, total: 8, updated_at: new Date().toISOString(), paper: null },
    }),
  });
  const card = stageCard("Enrich");
  expect(card).toHaveAttribute("aria-current", "step");
  const status = within(card).getByRole("status");
  expect(status).toHaveTextContent("Running: Looking up references");
  expect(status).not.toHaveTextContent("paper");
  expect(card).toHaveTextContent("Paper 2 of 8");
  expect(stageCard("Parse")).not.toHaveAttribute("aria-current");
  expect(screen.getAllByRole("status")).toHaveLength(1);
  const pipeline = screen.getByRole("region", { name: "Pipeline" });
  const now = screen.getByRole("region", { name: "Now running" });
  expect(pipeline.compareDocumentPosition(now) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("nothing running means no Now running panel", async () => {
  await renderApp({ summary: summary({ running: null }) });
  expect(screen.queryByRole("region", { name: "Now running" })).toBeNull();
});

test("the overview shows totals, enriched share, completed split and links", async () => {
  await renderApp({
    review: [reviewItem(1)],
    summary: summary({ documents: { parsed: 25, enriched: 3, notified: 4, skipped: 2, unsupported: 1 } }),
  });
  const overview = screen.getByRole("region", { name: "Overview" });
  const stat = (label: string) => within(overview).getByText(label).closest("div")!;
  expect(stat("Papers")).toHaveTextContent("35");
  expect(stat("Enriched")).toHaveTextContent("7 of 32");
  expect(stat("Completed")).toHaveTextContent("5");
  expect(stat("Completed")).toHaveTextContent("4 notified · 1 nothing to send");
  expect(within(stat("Problems")).getByRole("link", { name: "2" })).toHaveAttribute("href", "#problems");
  expect(within(stat("Needs review")).getByRole("link", { name: "1" })).toHaveAttribute("href", "#review");
});

test("the overview has no links when nothing needs attention", async () => {
  await renderApp({ summary: summary({ problems: {} }) });
  const overview = screen.getByRole("region", { name: "Overview" });
  expect(within(overview).queryByRole("link")).toBeNull();
});

test("the email-off chip is in the header, not a page banner", async () => {
  await renderApp();
  expect(within(screen.getByRole("banner")).getByText("Email off · dry run")).toBeInTheDocument();
  expect(screen.queryByText(/never sent/)).toBeNull();
});

test("the hash picks the selected status", async () => {
  window.location.hash = "#status=enriched";
  await renderApp();
  expect(queue("Check", 3)).toHaveAttribute("aria-pressed", "true");
});

test("an unknown hash falls back to the default selection", async () => {
  window.location.hash = "#status=nope";
  await renderApp();
  expect(queue("Enrich", 25)).toHaveAttribute("aria-pressed", "true");
});

test("papers table links DOIs and pages 10 at a time", async () => {
  await renderApp();
  const papers = screen.getByRole("region", { name: /^Enrich queue/ });
  expect(within(papers).getAllByRole("row")).toHaveLength(11);
  expect(within(papers).getByRole("link", { name: "Paper 1" })).toHaveAttribute("href", "https://doi.org/10.1/1");
  expect(within(papers).queryByRole("link", { name: "Paper 2" })).toBeNull();
  fireEvent.click(within(papers).getByRole("button", { name: "Show 10 more" }));
  await settle();
  expect(within(papers).getAllByRole("row")).toHaveLength(21);
});

test("problems blocks show the failure line and Retry all", async () => {
  const calls = await renderApp();
  const block = screen.getByRole("region", { name: /^Enrich\s*\d+$/ });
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
  const papers = screen.getByRole("region", { name: /^Enrich queue/ });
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
  expect(queue("Enrich", 25)).toBeInTheDocument();
  vi.useRealTimers();
});

test("Show 10 more keeps paging past 100 rows by offset", async () => {
  const calls = await renderApp({ total: 150 });
  const papers = screen.getByRole("region", { name: /^Enrich queue/ });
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
  const papers = screen.getByRole("region", { name: /^Enrich queue/ });
  expect(within(papers).getByRole("alert")).toHaveTextContent("Couldn't load papers: HTTP 500");
});

test("the skip link keeps the selected status", async () => {
  window.location.hash = "#status=enriched";
  await renderApp();
  fireEvent.click(screen.getByRole("link", { name: "Skip to content" }));
  await settle();
  expect(window.location.hash).toBe("#status=enriched");
  expect(queue("Check", 3)).toHaveAttribute("aria-pressed", "true");
});

test("problemText words skips, parks and failures differently", () => {
  const at = (kind: "failed" | "skipped" | "parked", stage: string, reason: string, attempts = 3) =>
    problemText({ error: { stage, reason, attempts, last_at: new Date().toISOString(), kind } } as Paper);
  expect(at("skipped", "parse", "no_file", 1)).toMatch(/^Skipped: no_file · /);
  expect(at("parked", "deliver", "parked")).toMatch(/^Delivery parked after 3 tries · /);
  expect(at("failed", "enrich", "ReadTimeout")).toMatch(/^Enrich failed: ReadTimeout · 3 tries · /);
});
