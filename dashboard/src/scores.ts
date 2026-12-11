import type { Run } from "./api";

export type Band = "pass" | "average" | "fail" | "none";

export interface Score {
  done: number;
  of: number;
  score: number | null;
}

export interface StageScores {
  parse: Score;
  enrich: Score;
  check: Score;
  gate: Score;
}

const PAST_GATED = ["gated", "delivering", "delivery_failed", "notified"];
const PAST_CHECKED = ["checked", ...PAST_GATED];
const PAST_ENRICHED = ["enriched", ...PAST_CHECKED];
const PAST_PARSED = ["parsed", ...PAST_ENRICHED];

const sum = (counts: Record<string, number>, statuses: string[]) =>
  statuses.reduce((total, s) => total + (counts[s] ?? 0), 0);

export function makeScore(done: number, of: number): Score {
  return { done, of, score: of === 0 ? null : Math.round((done / of) * 100) };
}

export function stageScores(documents: Record<string, number>): StageScores {
  const all = Object.values(documents).reduce((a, b) => a + b, 0);
  const parsed = sum(documents, PAST_PARSED);
  const enriched = sum(documents, PAST_ENRICHED);
  const checked = sum(documents, PAST_CHECKED);
  const gated = sum(documents, PAST_GATED);
  return {
    parse: makeScore(parsed + sum(documents, ["skipped", "unsupported"]), all),
    enrich: makeScore(enriched, parsed),
    check: makeScore(checked, enriched),
    gate: makeScore(gated, checked),
  };
}

export function runScore(runs: Run[]): Score {
  const finished = runs.filter((r) => r.finished_at !== null);
  return makeScore(finished.filter((r) => r.errors_count === 0).length, finished.length);
}

export function band(score: number | null): Band {
  if (score === null) return "none";
  if (score >= 90) return "pass";
  if (score >= 50) return "average";
  return "fail";
}
