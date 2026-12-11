import { useEffect, useRef, useState, useSyncExternalStore } from "react";

export interface PollClock {
  get: () => Date | null;
  subscribe: (listener: () => void) => () => void;
}

function createClock(): PollClock & { set: (date: Date) => void } {
  let value: Date | null = null;
  const listeners = new Set<() => void>();
  return {
    get: () => value,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    set: (date) => {
      value = date;
      listeners.forEach((l) => l());
    },
  };
}

export function useClock(clock: PollClock): Date | null {
  return useSyncExternalStore(clock.subscribe, clock.get);
}

/** Re-renders only when the response differs; the last-success time lives in `clock`. */
export function usePoll<T>(load: () => Promise<T>, intervalMs = 2000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [clock] = useState(createClock);
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let lastJson: string | undefined;
    let failing = false;
    const tick = async () => {
      try {
        const result = await loadRef.current();
        if (!active) return;
        const json = JSON.stringify(result);
        if (json !== lastJson) {
          lastJson = json;
          setData(result);
        }
        // setState(same value) can still trigger one extra render, so only clear a real error.
        if (failing) setError(null);
        failing = false;
        clock.set(new Date());
      } catch (e) {
        if (active) {
          failing = true;
          setError(e instanceof Error ? e : new Error(String(e)));
        }
      }
      if (active) timer = setTimeout(() => void tick(), intervalMs);
    };
    void tick();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [intervalMs, clock]);

  return { data, error, clock: clock as PollClock };
}
