import { ChartOptions, ColorType, CrosshairMode, DeepPartial, IChartApi, createChart } from "lightweight-charts";
import { useEffect, useRef, useState } from "react";
import { Theme, useTheme } from "../hooks/theme";

export const palette = (t: Theme) =>
  t === "dark"
    ? { bg: "#161b26", text: "#94a3b8", grid: "#1e2533", border: "#2a3345", up: "#26c281", down: "#ef5350", line: "#38bdf8" }
    : { bg: "#ffffff", text: "#475569", grid: "#eef2f6", border: "#dde3ea", up: "#0f9d63", down: "#d6293e", line: "#0284c7" };

export const baseOptions = (t: Theme): DeepPartial<ChartOptions> => {
  const p = palette(t);
  return {
    layout: { background: { type: ColorType.Solid, color: p.bg }, textColor: p.text, fontFamily: "Inter, system-ui, sans-serif" },
    grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
    rightPriceScale: { borderColor: p.border },
    timeScale: { borderColor: p.border, timeVisible: true, secondsVisible: false },
    crosshair: { mode: CrosshairMode.Normal },
  };
};

/** Creates a lightweight-chart in a div, keeps it sized and themed. */
export function useChart(height: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [chart, setChart] = useState<IChartApi | null>(null);
  const { theme } = useTheme();

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const c = createChart(el, { ...baseOptions(theme), width: el.clientWidth, height, autoSize: false });
    setChart(c);
    const ro = new ResizeObserver(() => c.applyOptions({ width: el.clientWidth }));
    ro.observe(el);
    return () => { ro.disconnect(); c.remove(); setChart(null); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height]);

  useEffect(() => { chart?.applyOptions(baseOptions(theme)); }, [chart, theme]);
  return { ref, chart, theme };
}

/** lightweight-charts needs strictly ascending unique times. */
export function ascendingUnique<T>(items: T[], getTime: (x: T) => number): Array<T & { _t: number }> {
  const sorted = [...items].sort((a, b) => getTime(a) - getTime(b));
  const out: Array<T & { _t: number }> = [];
  let last = -Infinity;
  for (const it of sorted) {
    let t = getTime(it);
    if (t <= last) t = last + 1;
    last = t;
    out.push({ ...it, _t: t });
  }
  return out;
}
