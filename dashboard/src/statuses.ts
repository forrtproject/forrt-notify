export const PATH_STATUSES = ["ingested", "parsed", "enriched", "checked", "gated", "notified"];
export const OFF_PATH_STATUSES = ["skipped", "unsupported", "delivering", "delivery_failed"];

export const statusLabel = (status: string) => {
  const text = status.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};
