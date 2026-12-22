import { afterEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";

afterEach(() => { cleanup(); localStorage.clear(); vi.restoreAllMocks(); });

class RO { observe() {} unobserve() {} disconnect() {} }
(globalThis as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO;

// charts need a canvas; stub the whole library
vi.mock("lightweight-charts", () => {
  const series = () => ({
    setData: vi.fn(), update: vi.fn(), applyOptions: vi.fn(), setMarkers: vi.fn(),
    createPriceLine: vi.fn(() => ({})), removePriceLine: vi.fn(),
  });
  return {
    ColorType: { Solid: "solid" }, CrosshairMode: { Normal: 0 },
    createChart: vi.fn(() => ({
      addCandlestickSeries: vi.fn(series), addHistogramSeries: vi.fn(series),
      addAreaSeries: vi.fn(series), addLineSeries: vi.fn(series),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
      timeScale: vi.fn(() => ({ fitContent: vi.fn() })),
      applyOptions: vi.fn(), remove: vi.fn(),
    })),
  };
});
