import { useCallback } from "react";
import { getProblems, retryStage } from "../api";
import { PROBLEM_STAGES, stageLabel } from "../statuses";
import { ActionButton } from "./ActionButton";
import { PaperList } from "./PaperList";

interface Props {
  problems: Record<string, number>;
  actions: boolean;
}

function StageProblems({ stage, count, actions }: { stage: string; count: number; actions: boolean }) {
  const load = useCallback((limit: number, offset: number) => getProblems(stage, limit, offset), [stage]);
  return (
    <section className="card" id={`problems-${stage}`} aria-labelledby={`problems-${stage}-h`}>
      <div className="card-head">
        <h3 className="card-h" id={`problems-${stage}-h`}>
          {stageLabel(stage)} <span className="count">{count}</span>
        </h3>
        {stage === "deliver" ? (
          <span className="muted">Delivery retries follow the retry policy</span>
        ) : (
          actions && (
            <ActionButton
              label="Retry all"
              ariaLabel={`Retry all ${stage} problems`}
              request={async () => {
                const { count: queued } = await retryStage(stage);
                return `Queued ${queued}`;
              }}
            />
          )
        )}
      </div>
      <PaperList load={load} actions={actions && stage !== "deliver"} empty="No problems" />
    </section>
  );
}

export function Problems({ problems, actions }: Props) {
  const stages = PROBLEM_STAGES.filter((stage) => (problems[stage] ?? 0) > 0);
  if (stages.length === 0) return null;
  return (
    <section className="block" id="problems" aria-labelledby="problems-h">
      <h2 className="block-h" id="problems-h">Problems</h2>
      {stages.map((stage) => (
        <StageProblems key={stage} stage={stage} count={problems[stage]} actions={actions} />
      ))}
    </section>
  );
}
