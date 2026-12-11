import { act, renderHook } from "@testing-library/react";
import { usePoll } from "./usePoll";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

function setup(load: () => Promise<unknown>) {
  let renders = 0;
  const hook = renderHook(() => {
    renders += 1;
    return usePoll(load, 1000);
  });
  return { hook, renders: () => renders };
}

test("an unchanged poll does not re-render but still advances the clock", async () => {
  const { hook, renders } = setup(async () => ({ n: 1 }));
  await act(async () => {});
  expect(hook.result.current.data).toEqual({ n: 1 });
  const rendersAfterLoad = renders();
  const firstStamp = hook.result.current.clock.get();

  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000);
  });
  expect(renders()).toBe(rendersAfterLoad);
  expect(hook.result.current.clock.get()!.getTime()).toBeGreaterThan(firstStamp!.getTime());
});

test("a changed poll re-renders with the new data", async () => {
  let n = 0;
  const { hook } = setup(async () => ({ n: n++ }));
  await act(async () => {});
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000);
  });
  expect(hook.result.current.data).toEqual({ n: 1 });
});

test("a failed poll keeps the data and reports the error", async () => {
  const load = vi.fn().mockResolvedValueOnce({ n: 1 }).mockRejectedValue(new Error("down"));
  const { hook } = setup(load);
  await act(async () => {});
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1000);
  });
  expect(hook.result.current.data).toEqual({ n: 1 });
  expect(hook.result.current.error?.message).toBe("down");
});
