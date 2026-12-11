export const PATH_STATUSES = ["ingested", "parsed", "enriched", "checked", "gated", "delivering", "notified"];
export const OFF_PATH_STATUSES = ["skipped", "unsupported", "delivery_failed"];
export const ALL_STATUSES = [...PATH_STATUSES, ...OFF_PATH_STATUSES];

export const PROBLEM_STAGES = ["parse", "enrich", "check", "gate", "deliver"];

export const statusLabel = (status: string) => {
  const text = status.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export const stageLabel = (stage: string) => statusLabel(stage);

export interface StageInfo {
  stage: string;
  description: string;
  queue: string | null;
}

/** `ready` is a virtual queue: gated papers still waiting to send. */
export const STAGES: StageInfo[] = [
  { stage: "ingest", description: "Fetch new preprints from OSF", queue: null },
  { stage: "parse", description: "Download the file and extract references (GROBID / JATS)", queue: "ingested" },
  { stage: "enrich", description: "Resolve reference DOIs via Crossref and OpenAlex", queue: "parsed" },
  { stage: "check", description: "Run the FLORA and Retraction Watch checks", queue: "enriched" },
  { stage: "gate", description: "Sort findings into auto-pass, review and reject", queue: "checked" },
  { stage: "deliver", description: "Write notifications (dry run, no email)", queue: "ready" },
];

export const OUTCOMES = ["done", "skipped", "unsupported", "delivery_failed"];

export const SELECTABLE = [...ALL_STATUSES, "ready", "done"];

const QUEUE_STAGE = Object.fromEntries(STAGES.filter((s) => s.queue).map((s) => [s.queue, s.stage]));

export const isQueue = (status: string) => status in QUEUE_STAGE;

export const selectionLabel = (status: string) =>
  isQueue(status) ? `${stageLabel(QUEUE_STAGE[status])} queue` : statusLabel(status);

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export interface Counts {
  papers: number;
  of: (status: string) => number;
}

export function countsOf(documents: Record<string, number>, nothingToSend: number): Counts {
  const gated = documents.gated ?? 0;
  const idle = Math.min(nothingToSend, gated);
  const of = (status: string) =>
    status === "ready" ? gated - idle : status === "done" ? (documents.notified ?? 0) + idle : (documents[status] ?? 0);
  return { papers: Object.values(documents).reduce((a, b) => a + b, 0), of };
}
