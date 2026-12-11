import { getSummary } from "./api";

afterEach(() => vi.restoreAllMocks());

test("summary drops the per-request timestamp so unchanged polls compare equal", async () => {
  const body = (at: string) => ({ database: "db", generated_at: at, documents: {}, findings: [], review: { pending: 0, next_expiry: null }, notifications: {}, lease: null });
  const responses = [body("2026-12-11T10:00:00Z"), body("2026-12-11T10:00:02Z")];
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => responses.shift() })));
  const first = JSON.stringify(await getSummary());
  const second = JSON.stringify(await getSummary());
  expect(first).toBe(second);
  expect(first).not.toContain("generated_at");
});
