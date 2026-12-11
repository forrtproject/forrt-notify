import { useEffect, useRef, useState } from "react";

export function usePoll<T>(load: () => Promise<T>, intervalMs = 5000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const result = await loadRef.current();
        if (!active) return;
        setData(result);
        setError(null);
        setUpdatedAt(new Date());
      } catch (e) {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      }
      if (active) timer = setTimeout(() => void tick(), intervalMs);
    };
    void tick();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [intervalMs]);

  return { data, error, updatedAt };
}
