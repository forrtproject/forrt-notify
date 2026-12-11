import { memo, useEffect, useRef, useState } from "react";
import { echarts, type ChartOption, type Colors } from "../charts/echarts";
import { useColors } from "../charts/useColors";

export interface ChartClick {
  dataIndex?: number;
  data?: unknown;
  name?: string;
}

interface Props {
  build: (colors: Colors) => object;
  height: number;
  label: string;
  onClick?: (event: ChartClick) => void;
}

/** One ECharts instance, created once; only the first draw animates. */
function ChartImpl({ build, height, label, onClick }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const inst = useRef<ReturnType<typeof echarts.init> | null>(null);
  const drawn = useRef(false);
  const [visible, setVisible] = useState(false);
  const colors = useColors();

  useEffect(() => {
    if (!el.current || visible) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true);
          io.disconnect();
        }
      },
      { rootMargin: "0px 0px -40px 0px" },
    );
    io.observe(el.current);
    return () => io.disconnect();
  }, [visible]);

  useEffect(() => {
    if (!visible || !el.current) return;
    const chart = echarts.init(el.current, undefined, { renderer: "svg" });
    inst.current = chart;
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(el.current);
    return () => {
      ro.disconnect();
      chart.dispose();
      inst.current = null;
      drawn.current = false;
    };
  }, [visible]);

  useEffect(() => {
    const chart = inst.current;
    if (!chart) return;
    // Entry animation plays once; later updates redraw in place so polls don't replay it.
    const option = drawn.current ? { ...build(colors), animation: false } : build(colors);
    chart.setOption(option as ChartOption, {
      notMerge: false,
      replaceMerge: ["series", "grid", "xAxis", "yAxis", "legend"],
    });
    drawn.current = true;
  }, [build, colors, visible]);

  useEffect(() => {
    const chart = inst.current;
    if (!chart || !onClick) return;
    chart.on("click", onClick as never);
    return () => {
      chart.off("click", onClick as never);
    };
  }, [onClick, visible]);

  return (
    <div
      ref={el}
      className={`chart${visible ? " is-visible" : ""}${onClick ? " is-clickable" : ""}`}
      style={{ height }}
      role="img"
      aria-label={label}
    />
  );
}

export const Chart = memo(ChartImpl);
