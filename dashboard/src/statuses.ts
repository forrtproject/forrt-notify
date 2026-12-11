export const PATH_STATUSES = ["ingested", "parsed", "enriched", "checked", "gated", "delivering", "notified"];
export const OFF_PATH_STATUSES = ["skipped", "unsupported", "delivery_failed"];
export const ALL_STATUSES = [...PATH_STATUSES, ...OFF_PATH_STATUSES];

export const PROBLEM_STAGES = ["parse", "enrich", "check", "gate", "deliver"];

export const statusLabel = (status: string) => {
  const text = status.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export const stageLabel = (stage: string) => statusLabel(stage);
