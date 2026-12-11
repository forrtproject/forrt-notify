import { useEffect, useRef, useState } from "react";
import { getDocuments, type DocumentRow } from "../api";
import { formatDate } from "../format";
import { statusLabel } from "./Funnel";

interface Props {
  status: string;
  onClose: () => void;
}

export function DocumentList({ status, onClose }: Props) {
  const [docs, setDocs] = useState<DocumentRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    heading.current?.focus();
  }, [status]);

  useEffect(() => {
    let active = true;
    setDocs(null);
    setFailed(false);
    getDocuments(status).then(
      (rows) => active && setDocs(rows),
      () => active && setFailed(true),
    );
    return () => {
      active = false;
    };
  }, [status]);

  return (
    <div className="card docs">
      <div className="docs-head">
        <h3 ref={heading} tabIndex={-1}>{statusLabel(status)}</h3>
        <button type="button" className="chip" onClick={onClose}>
          Close
        </button>
      </div>
      {failed ? (
        <p role="alert">Couldn't load documents.</p>
      ) : docs === null ? (
        <p className="muted">Loading…</p>
      ) : docs.length === 0 ? (
        <p className="muted">No documents with this status.</p>
      ) : (
        <ul className="plain">
          {docs.map((d) => (
            <li key={d.source_id} className="doc">
              <div>{d.title}</div>
              <div className="muted">
                {[d.provider, d.published_at && formatDate(d.published_at), d.doi]
                  .filter(Boolean)
                  .map((part, i) => (
                    <span key={i}>
                      {i > 0 && <span aria-hidden="true"> · </span>}
                      <span>{part}</span>
                    </span>
                  ))}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
