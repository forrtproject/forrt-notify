import type { Activity, Run, Summary } from "./api";
import { formatDateTime } from "./format";
import { runScore } from "./scores";
import type { Answer } from "./components/Tone";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const sum = (counts: Record<string, number>, keys: string[]) => keys.reduce((a, k) => a + (counts[k] ?? 0), 0);

export const totalDocuments = (documents: Record<string, number>) =>
  Object.values(documents).reduce((a, b) => a + b, 0);

export function stagesAnswer({ documents }: Summary): Answer {
  const total = totalDocuments(documents);
  const waiting = documents.ingested ?? 0;
  const failed = documents.delivery_failed ?? 0;
  if (total === 0) return { tone: "none", verdict: "No data", text: "No documents have been ingested yet." };
  if (failed > 0) {
    return { tone: "bad", verdict: "Problem", text: `${plural(failed, "delivery", "deliveries")} failed.` };
  }
  if (waiting > 0) {
    return { tone: "warn", verdict: "Attention", text: `${waiting} of ${total} documents are waiting to be parsed.` };
  }
  return { tone: "good", verdict: "OK", text: `All ${total} documents have been parsed.` };
}

export function activityAnswer({ days }: Activity, window: number): Answer {
  const total = days.reduce((a, d) => a + totalDocuments(d.statuses), 0);
  if (total === 0) return { tone: "none", verdict: "No data", text: `No documents arrived in the last ${window} days.` };
  return { tone: "good", verdict: "OK", text: `${plural(total, "document")} arrived in the last ${window} days.` };
}

export function runsAnswer(runs: Run[]): Answer {
  const { done, of } = runScore(runs);
  if (of === 0) return { tone: "none", verdict: "No data", text: "No finished runs yet." };
  if (done < of) {
    return { tone: "bad", verdict: "Problem", text: `${plural(of - done, "run")} had errors out of ${of} recent runs.` };
  }
  return { tone: "good", verdict: "OK", text: `${done} of ${of} recent runs finished without errors.` };
}

export function findingsAnswer({ findings }: Summary): Answer {
  const total = findings.reduce((a, f) => a + f.count, 0);
  if (total === 0) return { tone: "none", verdict: "No data", text: "No findings yet." };
  const pending = findings.filter((f) => f.gate_status === "pending_review").reduce((a, f) => a + f.count, 0);
  const text = `${plural(total, "finding")} across ${plural(new Set(findings.map((f) => f.check_module)).size, "check")}.`;
  return pending > 0
    ? { tone: "warn", verdict: "Attention", text: `${text} ${pending} pending review.` }
    : { tone: "good", verdict: "OK", text };
}

export function reviewAnswer({ review }: Summary): Answer {
  if (review.pending === 0) return { tone: "good", verdict: "OK", text: "Nothing waiting." };
  const expiry = review.next_expiry ? `; next expires ${formatDateTime(review.next_expiry)}` : "";
  return { tone: "warn", verdict: "Attention", text: `${plural(review.pending, "finding")} pending${expiry}` };
}

export function notificationsAnswer({ notifications }: Summary): Answer {
  const total = sum(notifications, Object.keys(notifications));
  const failed = notifications.failed ?? 0;
  if (failed > 0) return { tone: "bad", verdict: "Problem", text: `${failed} of ${total} notifications failed.` };
  if (total === 0) return { tone: "none", verdict: "No data", text: "No notifications yet." };
  return { tone: "good", verdict: "OK", text: `${plural(total, "notification")} written, not emailed.` };
}
