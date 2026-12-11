import type { Run } from "./api";
import { band, runScore, stageScores } from "./scores";

const counts = { ingested: 2, parsed: 1, enriched: 1, gated: 4, notified: 2, skipped: 1 };

test("computes stage done/of from cumulative status counts", () => {
  const s = stageScores(counts);
  expect(s.parse).toMatchObject({ done: 9, of: 11, score: 82 });
  expect(s.enrich).toMatchObject({ done: 7, of: 8, score: 88 });
  expect(s.check).toMatchObject({ done: 6, of: 7, score: 86 });
  expect(s.gate).toMatchObject({ done: 6, of: 6, score: 100 });
});

test("counts delivery statuses as past gated", () => {
  const s = stageScores({ gated: 1, delivering: 1, delivery_failed: 1, notified: 1 });
  expect(s.gate).toMatchObject({ done: 4, of: 4 });
});

test("has no score when nothing is eligible", () => {
  const s = stageScores({});
  for (const stage of [s.parse, s.enrich, s.check, s.gate]) {
    expect(stage).toEqual({ done: 0, of: 0, score: null });
  }
});

const run = (over: Partial<Run>): Run => ({
  id: 1,
  stage: "ingest",
  source: null,
  started_at: "2026-12-10T10:00:00Z",
  finished_at: "2026-12-10T10:01:00Z",
  duration_seconds: 60,
  items_processed: 1,
  errors_count: 0,
  stopped_early: false,
  meta: {},
  ...over,
});

test("scores finished runs without errors", () => {
  const runs = [run({}), run({ errors_count: 1 }), run({ finished_at: null })];
  expect(runScore(runs)).toEqual({ done: 1, of: 2, score: 50 });
  expect(runScore([run({ finished_at: null })])).toEqual({ done: 0, of: 0, score: null });
});

test("bands follow Lighthouse thresholds", () => {
  expect(band(49)).toBe("fail");
  expect(band(50)).toBe("average");
  expect(band(89)).toBe("average");
  expect(band(90)).toBe("pass");
  expect(band(null)).toBe("none");
});
