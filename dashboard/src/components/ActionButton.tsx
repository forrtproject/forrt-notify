import { useAction } from "../useAction";
import { ActionStatus } from "./ActionStatus";

interface Props {
  label: string;
  request: () => Promise<string | null>;
  ariaLabel?: string;
}

export function ActionButton({ label, request, ariaLabel }: Props) {
  const action = useAction();
  return (
    <span className="action">
      <button
        type="button"
        className="btn"
        aria-label={ariaLabel}
        disabled={action.pending}
        onClick={() => void action.perform(request)}
      >
        {label}
      </button>
      <ActionStatus action={action} />
    </span>
  );
}
