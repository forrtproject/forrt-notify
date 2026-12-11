import { useCallback, useState } from "react";

export interface ActionState {
  pending: boolean;
  message: string | null;
  error: string | null;
  perform: (request: () => Promise<string | null>) => Promise<boolean>;
}

/** Runs one request at a time; a resolved string is the success message, a rejection its error text. */
export function useAction(): ActionState {
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const perform = useCallback(async (request: () => Promise<string | null>) => {
    setPending(true);
    setMessage(null);
    setError(null);
    try {
      setMessage(await request());
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      setPending(false);
    }
  }, []);

  return { pending, message, error, perform };
}
