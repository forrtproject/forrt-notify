import { useEffect, useState } from "react";
import type { Lease } from "../api";
import { formatAgo, formatTime } from "../format";
import { useTheme } from "../theme";

interface Props {
  lease: Lease | null | undefined;
  updatedAt: Date | null;
  actions?: boolean;
}

function ThemeIcon({ dark }: { dark: boolean }) {
  return dark ? (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M13.5 9.5A5.5 5.5 0 0 1 6.5 2.5a5.5 5.5 0 1 0 7 7z" fill="currentColor" />
    </svg>
  ) : (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <circle cx="8" cy="8" r="3" fill="currentColor" />
      <g stroke="currentColor" strokeWidth="1.2" strokeLinecap="round">
        <line x1="8" y1="1" x2="8" y2="2.5" />
        <line x1="8" y1="13.5" x2="8" y2="15" />
        <line x1="1" y1="8" x2="2.5" y2="8" />
        <line x1="13.5" y1="8" x2="15" y2="8" />
        <line x1="3.1" y1="3.1" x2="4.2" y2="4.2" />
        <line x1="11.8" y1="11.8" x2="12.9" y2="12.9" />
        <line x1="12.9" y1="3.1" x2="11.8" y2="4.2" />
        <line x1="4.2" y1="11.8" x2="3.1" y2="12.9" />
      </g>
    </svg>
  );
}

export function Header({ lease, updatedAt, actions }: Props) {
  const [now, setNow] = useState(() => new Date());
  const { theme, toggle } = useTheme();
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  return (
    <header className="topbar">
      <div className="brand">
        <img src="/logo.svg" alt="FORRT" height={22} />
        <span className="brand-div" aria-hidden="true" />
        <span className="brand-name">Notify</span>
        <span className="beta-tag">Pipeline</span>
      </div>
      <div className="topbar-nav">
        <span className="run-pill">
          <span className={lease ? "dot dot-running" : "dot"} aria-hidden="true" />
          {lease === undefined ? (
            <span className="unknown">Unknown</span>
          ) : lease ? (
            `Running · ${lease.holder} · until ${formatTime(lease.expires_at)}`
          ) : (
            "Idle"
          )}
        </span>
        <span className="chip" title="Email is off: notifications are written to files, never sent.">
          Email off · dry run
        </span>
        {actions === false && <span className="read-only">Read-only</span>}
        {updatedAt && <span className="updated">Updated {formatAgo(updatedAt, now)}</span>}
        <button
          type="button"
          className="theme-btn"
          onClick={toggle}
          aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
        >
          <ThemeIcon dark={theme === "dark"} />
        </button>
      </div>
    </header>
  );
}
