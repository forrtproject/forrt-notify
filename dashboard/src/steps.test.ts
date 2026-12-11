import type { Run } from "./api";
import { rateBand, runRate, stepSeries, stepSummary, stepTotals, stepsAnswer } from "./steps";

const run = (id: number, items: number, errors: number, started = `2026-12-10T1${id}:00:00Z`, stage = "parse"): Run => ({
  id,
  stage,
  source: null,
  started_at: started,
  finished_at: null,
  duration_seconds: null,
  items_processed: items,
  errors_count: errors,
  stopped_early: null,
  meta: {},
});

test("a run's success rate is items over items plus errors, null when idle", () => {
  expect(runRate(run(1, 9, 1))).toBe(90);
  expect(runRate(run(1, 0, 4))).toBe(0);
  expect(runRate(run(1, 0, 0))).toBeNull();
});

test("totals sum items and errors and derive the overall rate", () => {
  expect(stepTotals([run(1, 8, 2), run(2, 12, 0)])).toEqual({ runs: 2, items: 20, errors: 2, rate: (20 / 22) * 100 });
  expect(stepTotals([run(1, 0, 0)]).rate).toBeNull();
  expect(stepTotals([])).toEqual({ runs: 0, items: 0, errors: 0, rate: null });
});

test("bands split at 95 and 80", () => {
  expect(rateBand(100)).toBe("good");
  expect(rateBand(95)).toBe("good");
  expect(rateBand(94.9)).toBe("warn");
  expect(rateBand(80)).toBe("warn");
  expect(rateBand(79.9)).toBe("bad");
  expect(rateBand(null)).toBe("none");
});

test("the series runs oldest first, keeps gaps and marks failed runs", () => {
  const runs = [run(3, 5, 5, "2026-12-10T12:00:00Z"), run(2, 0, 0, "2026-12-10T11:00:00Z"), run(1, 10, 0, "2026-12-10T10:00:00Z")];
  const s = stepSeries(runs);
  expect(s.points.map((p) => p.id)).toEqual([1, 2, 3]);
  expect(s.rates).toEqual([100, null, 50]);
  expect(s.items).toEqual([10, 0, 5]);
  expect(s.errors).toEqual([0, 0, 5]);
  expect(s.failed).toEqual([false, false, true]);
  expect(s.startedAt).toEqual(["2026-12-10T10:00:00Z", "2026-12-10T11:00:00Z", "2026-12-10T12:00:00Z"]);
});

test("the summary names the overall rate and the lowest run", () => {
  const runs = [run(2, 4, 1, "2026-12-11T14:05:00Z"), run(1, 10, 0, "2026-12-11T10:00:00Z")];
  const text = stepSummary("Parse", runs);
  expect(text).toMatch(/^Parse succeeded on 93% of documents across the last 2 runs; the lowest run was 80% on /);
  expect(stepSummary("Parse", [])).toBe("No parse runs yet.");
  expect(stepSummary("Parse", [run(1, 0, 0)])).toBe("Parse had nothing to process in the last 1 run.");
});

test("the section answer follows the worst step", () => {
  const runs = [run(1, 10, 0, undefined, "ingest"), run(2, 4, 1, undefined, "parse")];
  expect(stepsAnswer(runs)).toMatchObject({ tone: "warn", verdict: "Attention", text: "Parse is the weakest step at 80% success." });
  expect(stepsAnswer([run(1, 1, 9, undefined, "gate")]).tone).toBe("bad");
  expect(stepsAnswer([])).toMatchObject({ tone: "none", verdict: "No data" });
});
