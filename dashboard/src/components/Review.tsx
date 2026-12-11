import { useState } from "react";
import { ApiError, decide, type ReviewItem } from "../api";
import { formatExpiry } from "../format";
import { useAction } from "../useAction";
import { ActionStatus } from "./ActionStatus";

const NOTE_MAX = 500;

function DoiLink({ doi }: { doi: string | null }) {
  if (!doi) return <span className="muted">none</span>;
  return <a href={`https://doi.org/${doi}`} target="_blank" rel="noreferrer">{doi}</a>;
}

function conflictText(detail: string): string {
  if (detail.includes("not pending_review")) return "Already decided";
  if (detail.includes("expired")) return "Expired";
  return detail;
}

function ReviewCard({ item, actions, onDecided }: { item: ReviewItem; actions: boolean; onDecided: () => void }) {
  const [note, setNote] = useState("");
  const action = useAction();
  const noteId = `note-${item.finding_id}`;

  const submit = (verdict: "approve" | "reject") =>
    action.perform(async () => {
      try {
        await decide(item.finding_id, verdict, note.trim());
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) throw new Error(conflictText(e.message));
        throw e;
      }
      onDecided();
      return null;
    });

  return (
    <li className="card review-card">
      <h3 className="card-h">{item.preprint_title}</h3>
      <p className="hint-line">
        {item.check_module}
        {item.category ? ` · ${item.category}` : ""}
        {item.expires_at ? ` · ${formatExpiry(item.expires_at)}` : ""}
      </p>
      {item.reference_text && <blockquote className="reference">{item.reference_text}</blockquote>}
      <dl className="facts">
        <div><dt>Cited DOI</dt><dd><DoiLink doi={item.cited_doi} /></dd></div>
        <div><dt>Matched DOI</dt><dd><DoiLink doi={item.matched_doi} /></dd></div>
        {item.distance !== null && <div><dt>Distance</dt><dd>{item.distance}</dd></div>}
      </dl>
      {item.evidence && <p className="evidence">{item.evidence}</p>}
      {actions && (
        <div className="decide">
          <label htmlFor={noteId}>Note (optional)</label>
          <textarea
            id={noteId}
            rows={2}
            maxLength={NOTE_MAX}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="decide-row">
            <button
              type="button"
              className="btn btn-primary"
              aria-label={`Approve: ${item.preprint_title}`}
              disabled={action.pending}
              onClick={() => void submit("approve")}
            >
              Approve
            </button>
            <button
              type="button"
              className="btn"
              aria-label={`Reject: ${item.preprint_title}`}
              disabled={action.pending}
              onClick={() => void submit("reject")}
            >
              Reject
            </button>
            <ActionStatus action={action} />
          </div>
        </div>
      )}
    </li>
  );
}

export function Review({ items, actions }: { items: ReviewItem[] | null; actions: boolean }) {
  const [decided, setDecided] = useState<ReadonlySet<number>>(new Set());
  const open = (items ?? []).filter((item) => !decided.has(item.finding_id));

  return (
    <section className="block" id="review" aria-labelledby="review-h">
      <h2 className="block-h" id="review-h">
        Needs review <span className="count">{open.length}</span>
      </h2>
      {items === null ? (
        <p className="muted">Loading…</p>
      ) : open.length === 0 ? (
        <p className="muted">Nothing waiting for review</p>
      ) : (
        <ul className="review-list">
          {open.map((item) => (
            <ReviewCard
              key={item.finding_id}
              item={item}
              actions={actions}
              onDecided={() => setDecided((ids) => new Set(ids).add(item.finding_id))}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
