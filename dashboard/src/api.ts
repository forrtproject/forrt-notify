export interface Lease {
  holder: string;
  started_at: string;
  expires_at: string;
}

export interface Progress {
  enriched: number;
  notified: number;
  nothing_to_send: number;
  completed: number;
}

export interface Running {
  stage: string | null;
  started_at: string;
  step: string | null;
  detail: string | null;
  position: number | null;
  total: number | null;
  updated_at: string | null;
  paper: { source_id: string; title: string; doi: string | null } | null;
}

export interface LastRun {
  stage: string;
  finished_at: string;
  items_processed: number;
  errors_count: number;
  stopped_early: boolean;
  stop_reason: string | null;
  title: string | null;
  hint: string | null;
  detail: string | null;
}

export interface Summary {
  database: string;
  documents: Record<string, number>;
  problems: Record<string, number>;
  problems_by_status: Record<string, number>;
  progress: Progress;
  review: { pending: number; next_expiry: string | null };
  lease: Lease | null;
  actions: boolean;
  running?: Running | null;
  last_runs?: LastRun[];
}

export interface PaperError {
  stage: string;
  reason: string;
  attempts: number;
  last_at: string;
  kind: "failed" | "skipped" | "parked";
  message?: string | null;
  title?: string;
  hint?: string | null;
}

export interface Paper {
  source_id: string;
  title: string;
  doi: string | null;
  provider: string | null;
  published_at: string | null;
  status: string;
  references: number;
  findings: number;
  retry_stage: string | null;
  error: PaperError | null;
}

export interface Page {
  total: number;
  rows: Paper[];
}

export interface ReviewItem {
  finding_id: number;
  preprint_title: string;
  preprint_doi: string | null;
  check_module: string;
  category: string | null;
  reference_text: string | null;
  cited_doi: string | null;
  matched_doi: string | null;
  distance: number | null;
  evidence: string | null;
  created_at: string | null;
  expires_at: string | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function get<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return (await response.json()) as T;
}

async function detailOf(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // Non-JSON error body: fall through to the status.
  }
  return `HTTP ${response.status}`;
}

export async function post<T>(url: string, body?: unknown): Promise<T> {
  const response = await fetch(url, {
    method: "POST",
    headers: { "X-Forrt-Notify": "1", "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new ApiError(response.status, await detailOf(response));
  return (await response.json()) as T;
}

export const getSummary = () => get<Summary>("/api/summary");

export const getPapers = (status: string, limit: number, offset = 0) =>
  get<Page>(`/api/papers?status=${encodeURIComponent(status)}&limit=${limit}&offset=${offset}`);

export const getProblems = (stage: string, limit: number, offset = 0) =>
  get<Page>(`/api/problems?stage=${encodeURIComponent(stage)}&limit=${limit}&offset=${offset}`);

export const getReview = async () => (await get<{ items: ReviewItem[] }>("/api/review")).items;

export const retryPaper = (sourceId: string) =>
  post<{ stage: string }>(`/api/papers/${encodeURIComponent(sourceId)}/retry`);

export const retryStage = (stage: string) =>
  post<{ count: number }>(`/api/problems/${encodeURIComponent(stage)}/retry`);

export const decide = (findingId: number, verdict: "approve" | "reject", note: string) =>
  post<{ status: string }>(`/api/review/${findingId}/${verdict}`, note ? { note } : {});
