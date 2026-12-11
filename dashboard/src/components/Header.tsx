import type { Lease } from "../api";
import { formatAgo, formatTime } from "../format";
import { useEffect, useState } from "react";

interface Props {
  database: string;
  lease: Lease | null | undefined;
  updatedAt: Date | null;
}

export function Header({ database, lease, updatedAt }: Props) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  return (
    <header className="header">
      <div>
        <h1>FORRT Notify pipeline</h1>
        <span className="muted">{database}</span>
      </div>
      <div className="header-status">
        <span className="badge">
          <span className={lease ? "dot dot-running" : "dot"} aria-hidden="true" />
          {lease === undefined ? (
            <span className="muted">Unknown</span>
          ) : lease ? (
            `Running · ${lease.holder} · until ${formatTime(lease.expires_at)}`
          ) : (
            "Idle"
          )}
        </span>
        {updatedAt && <span className="muted">Updated {formatAgo(updatedAt, now)}</span>}
      </div>
    </header>
  );
}
