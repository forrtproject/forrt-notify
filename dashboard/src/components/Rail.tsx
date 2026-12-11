import { useEffect, useState } from "react";
import { ToneIcon, type Tone } from "./Tone";

export interface RailItem {
  id: string;
  label: string;
  tone: Tone;
  count: number | null;
}

export function Rail({ items }: { items: RailItem[] }) {
  const [active, setActive] = useState(items[0]?.id);
  const key = items.map((i) => i.id).join();

  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const els = key.split(",").map((id) => document.getElementById(id)).filter((e): e is HTMLElement => !!e);
    const io = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible[0]) setActive(visible[0].target.id);
      },
      { rootMargin: "-90px 0px -65% 0px" },
    );
    els.forEach((e) => io.observe(e));
    return () => io.disconnect();
  }, [key]);

  return (
    <nav className="rail" aria-label="On this page">
      <span className="rail-title">On this page</span>
      <ul>
        {items.map(({ id, label, tone, count }) => (
          <li key={id}>
            <a
              href={`#${id}`}
              className={active === id ? "is-active" : ""}
              aria-current={active === id ? "location" : undefined}
            >
              <span className="rail-label">{label}</span>
              <span className="rail-count">{count ?? "–"}</span>
              <ToneIcon tone={tone} size={14} label />
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
