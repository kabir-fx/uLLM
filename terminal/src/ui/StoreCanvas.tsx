import { useEffect, useRef, type CanvasHTMLAttributes } from "react";
import type { TelemetryStore } from "../store";
import type { Palette, Pen } from "./draw";

export type Draw<V = undefined> = (
  pen: Pen,
  store: TelemetryStore,
  width: number,
  height: number,
  palette: Palette,
  view: V,
) => void;

interface Props<V> extends CanvasHTMLAttributes<HTMLCanvasElement> {
  store: TelemetryStore;
  draw: Draw<V>;
  /** What the panel shows beside the store; a new value redraws. */
  view?: V;
}

/**
 * React keeps one canvas element and never draws on it. A loop on `requestAnimationFrame` draws
 * when the store's version, the view or the canvas size changed (T1). `draw` must be stable, a
 * module-level function, or the loop restarts each time the panel re-renders.
 */
export function StoreCanvas<V = undefined>({ store, draw, view, ...attributes }: Props<V>) {
  const ref = useRef<HTMLCanvasElement>(null);
  const viewRef = useRef(view);
  viewRef.current = view;
  useEffect(() => {
    const canvas = ref.current!;
    const pen = canvas.getContext("2d")!;
    const palette = readPalette(canvas);
    let width = 0;
    let height = 0;
    let drawn = -1;
    let drawnView: V | undefined;
    const resize = new ResizeObserver(() => {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      canvas.width = Math.round(width * devicePixelRatio);
      canvas.height = Math.round(height * devicePixelRatio);
      drawn = -1;
    });
    resize.observe(canvas);
    let frame = requestAnimationFrame(function tick() {
      if (width > 0 && height > 0 && (drawn !== store.version || drawnView !== viewRef.current)) {
        drawn = store.version;
        drawnView = viewRef.current;
        pen.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
        draw(pen, store, width, height, palette, drawnView as V);
      }
      frame = requestAnimationFrame(tick);
    });
    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
    };
  }, [store, draw]);
  return <canvas ref={ref} {...attributes} />;
}

const OWNER_COLOURS = 10;

function readPalette(el: Element): Palette {
  const css = getComputedStyle(el);
  const get = (name: string) => css.getPropertyValue(name).trim();
  return {
    text: get("--dim"),
    grid: get("--line"),
    prefill: get("--prefill"),
    decode: get("--decode"),
    rise: get("--rise"),
    fall: get("--fall"),
    free: get("--kv-free"),
    cached: get("--kv-cached"),
    shared: get("--kv-shared"),
    owners: Array.from({ length: OWNER_COLOURS }, (_, i) => get(`--kv-owner-${i}`)),
  };
}
