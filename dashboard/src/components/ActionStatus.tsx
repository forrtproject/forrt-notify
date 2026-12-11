import type { ActionState } from "../useAction";

export function ActionStatus({ action }: { action: Pick<ActionState, "message" | "error"> }) {
  return (
    <span className={action.error ? "action-status is-error" : "action-status"} aria-live="polite">
      {action.error ?? action.message}
    </span>
  );
}
