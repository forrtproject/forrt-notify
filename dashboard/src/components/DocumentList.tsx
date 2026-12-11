import { useEffect, useRef, useState } from "react";
import { getDocuments, type DocumentRow } from "../api";
import { formatDate } from "../format";
import { statusLabel } from "../statuses";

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
    <div className="card docs" id="documents">
      <div className="card-head">
        <h3 ref={heading} tabIndex={-1} className="card-h">{statusLabel(status)}</h3>
        <button type="button" className="ghost-btn" onClick={onClose}>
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
        <div className="table-wrap">
          <table className="data-table">
            <caption className="visually-hidden">{`Documents with status ${statusLabel(status)}`}</caption>
            <thead>
              <tr>
                <th scope="col">Title</th>
                <th scope="col">Provider</th>
                <th scope="col">Published</th>
                <th scope="col">DOI</th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.source_id}>
                  <th scope="row">{d.title}</th>
                  <td>{d.provider ?? "—"}</td>
                  <td>{d.published_at ? formatDate(d.published_at) : "—"}</td>
                  <td className="mono">{d.doi ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
