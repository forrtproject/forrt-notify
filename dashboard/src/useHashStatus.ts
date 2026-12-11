import { useCallback, useSyncExternalStore } from "react";

const read = () => new URLSearchParams(window.location.hash.slice(1)).get("status");

const subscribe = (listener: () => void) => {
  window.addEventListener("hashchange", listener);
  return () => window.removeEventListener("hashchange", listener);
};

/** The `#status=` value of the URL, and a setter that updates it. */
export function useHashStatus(): [string | null, (status: string) => void] {
  const status = useSyncExternalStore(subscribe, read);
  const select = useCallback((next: string) => {
    window.location.hash = `status=${encodeURIComponent(next)}`;
  }, []);
  return [status, select];
}
