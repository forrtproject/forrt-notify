import { useCallback, useState } from "react";
import type { Page, Paper } from "../api";
import { usePoll } from "../usePoll";
import { PaperTable } from "./PaperTable";

const PAGE_SIZE = 10;

interface Props {
  load: (limit: number, offset: number) => Promise<Page>;
  actions: boolean;
  empty: string;
}

/** Polls the first page; "Show more" appends the next page by offset. */
export function PaperList({ load, actions, empty }: Props) {
  const [more, setMore] = useState<Paper[]>([]);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const fetchFirst = useCallback(() => load(PAGE_SIZE, 0), [load]);
  const { data, error } = usePoll(fetchFirst);

  const showMore = async () => {
    setLoadingMore(true);
    setMoreError(null);
    try {
      const next = await load(PAGE_SIZE, PAGE_SIZE + more.length);
      setMore((rows) => [...rows, ...next.rows]);
    } catch (e) {
      setMoreError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingMore(false);
    }
  };

  const failure = moreError ?? (data ? null : (error?.message ?? null));
  const alert = failure && <p role="alert" className="muted">Couldn't load papers: {failure}</p>;

  if (!data) return alert ?? <p className="muted">Loading…</p>;
  if (data.rows.length === 0) return <>{alert}<p className="muted">{empty}</p></>;
  const firstIds = new Set(data.rows.map((p) => p.source_id));
  const rows = [...data.rows, ...more.filter((p) => !firstIds.has(p.source_id))];
  return (
    <>
      <PaperTable rows={rows} actions={actions} />
      {alert}
      <div className="list-foot">
        <span className="muted">Showing {rows.length} of {data.total}</span>
        {rows.length < data.total && (
          <button type="button" className="btn" disabled={loadingMore} onClick={() => void showMore()}>
            Show {PAGE_SIZE} more
          </button>
        )}
      </div>
    </>
  );
}
