import type { ReactNode } from "react";
import type { Lease } from "../api";
import { useClock, type PollClock } from "../usePoll";
import { Header } from "./Header";

interface Props {
  lease: Lease | null | undefined;
  clock: PollClock;
  children: ReactNode;
}

export function Shell({ lease, clock, children }: Props) {
  const updatedAt = useClock(clock);
  return (
    <div className="app">
      <a className="skip-link" href="#main">Skip to content</a>
      <Header lease={lease} updatedAt={updatedAt} />
      <main id="main" tabIndex={-1}>{children}</main>
      <footer className="footer">
        <span>FORRT · Framework for Open and Reproducible Research Training</span>
        <span>Notify pipeline dashboard · read-only</span>
      </footer>
    </div>
  );
}
