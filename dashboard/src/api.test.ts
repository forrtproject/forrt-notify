import { ApiError, decide, getPapers, retryPaper } from "./api";

afterEach(() => vi.restoreAllMocks());

const reply = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });

test("post sends the guard header and returns the body", async () => {
  const fetchMock = vi.fn(async () => reply(202, { stage: "parse" }));
  vi.stubGlobal("fetch", fetchMock);
  expect(await retryPaper("a/b")).toEqual({ stage: "parse" });
  expect(fetchMock).toHaveBeenCalledWith("/api/papers/a%2Fb/retry", {
    method: "POST",
    headers: { "X-Forrt-Notify": "1", "Content-Type": "application/json" },
    body: undefined,
  });
});

test("post throws the server's detail on a non-2xx response", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => reply(409, { detail: "A pipeline run is in progress" })));
  const error = await retryPaper("x").catch((e) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ status: 409, message: "A pipeline run is in progress" });
});

test("post falls back to the status when the body has no detail", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 500, json: async () => { throw new Error("bad"); } })));
  await expect(retryPaper("x")).rejects.toThrow("HTTP 500");
});

test("decide sends the note only when there is one", async () => {
  const fetchMock = vi.fn(async () => reply(200, { status: "approved" }));
  vi.stubGlobal("fetch", fetchMock);
  await decide(7, "approve", "looks right");
  await decide(7, "reject", "");
  const bodies = fetchMock.mock.calls.map((c) => (c as unknown as [string, RequestInit])[1].body);
  expect(bodies).toEqual(['{"note":"looks right"}', "{}"]);
});

test("get requests a page with the status, limit and offset", async () => {
  const fetchMock = vi.fn(async () => reply(200, { total: 0, rows: [] }));
  vi.stubGlobal("fetch", fetchMock);
  await getPapers("delivery_failed", 20, 40);
  expect(fetchMock).toHaveBeenCalledWith("/api/papers?status=delivery_failed&limit=20&offset=40");
});
