export interface FindingCount {
  check_module: string;
  gate_status: string;
  count: number;
}

export interface Lease {
  holder: string;
  started_at: string;
  expires_at: string;
}

export interface Summary {
  database: string;
  documents: Record<string, number>;
  findings: FindingCount[];
  review: { pending: number; next_expiry: string | null };
  notifications: Record<string, number>;
  lease: Lease | null;
}

export interface Run {
  id: number;
  stage: string;
  source: string | null;
  started_at: string;
  finished_at: string | null;
  duration_seconds: number | null;
  items_processed: number;
  errors_count: number;
  stopped_early: boolean | null;
  meta: Record<string, unknown>;
}

export interface DocumentRow {
  source_id: string;
  title: string;
  provider: string | null;
  status: string;
  doi: string | null;
  published_at: string;
}

export interface ActivityDay {
  date: string;
  statuses: Record<string, number>;
}

export interface Activity {
  days: ActivityDay[];
  providers: Record<string, number>;
}

async function get<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return (await response.json()) as T;
}

// generated_at changes on every request, so drop it or every poll would look like new data.
export const getSummary = async (): Promise<Summary> => {
  const { generated_at: _ignored, ...summary } = await get<Summary & { generated_at?: string }>("/api/summary");
  return summary;
};

export const getRuns = async (limit = 50, stage?: string) =>
  (await get<{ runs: Run[] }>(`/api/runs?${stage ? `stage=${stage}&` : ""}limit=${limit}`)).runs;

export interface StepPage {
  step: string;
  total: number;
  columns: string[];
  rows: (string | number | null)[][];
}

export const getStepItems = (step: string, limit = 10, offset = 0) =>
  get<StepPage>(`/api/steps/${step}?limit=${limit}&offset=${offset}`);

export const getDocuments = async (status: string, limit = 100) =>
  (
    await get<{ documents: DocumentRow[] }>(
      `/api/documents?status=${encodeURIComponent(status)}&limit=${limit}`,
    )
  ).documents;

export const getActivity = (days = 30) => get<Activity>(`/api/activity?days=${days}`);
