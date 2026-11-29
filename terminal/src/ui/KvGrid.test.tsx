import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TelemetryStore } from "../store";
import * as ev from "../testing/events";
import { KvGrid } from "./KvGrid";
import { RequestsTable } from "./RequestsTable";

function storeWith(groups: ev.Event[][]): TelemetryStore {
  const store = new TelemetryStore(() => {});
  ev.frames(groups).forEach((f) => store.ingest(f));
  return store;
}

const sized = ev.hello({ kv: { block_size: 16, num_blocks: 4, capacity_tokens: 64 } });

describe("KvGrid", () => {
  it("counts the pool's blocks by state, all free before the first snapshot", () => {
    const store = storeWith([[sized]]);
    const html = renderToStaticMarkup(<KvGrid store={store} selected={null} onSelect={() => {}} />);
    expect(html).toContain("0 owned · 0 shared · 0 cached · 4 free");
    expect(html).toMatch(/aria-label="KV block grid"[\s\S]*<canvas/);
  });

  it("says how many blocks the selected request owns alone", () => {
    const store = storeWith([[sized, ev.arrived(0, "a"), ev.admitted(0, "a")], [ev.snapshot(1, ["a"], [3, 3, 2, 1])]]);
    const html = renderToStaticMarkup(<KvGrid store={store} selected="a" onSelect={() => {}} />);
    expect(html).toContain("2 owned · 1 shared · 1 cached · 0 free");
    expect(html).toContain("a owns 2 blocks alone");
  });

  it("says when hello gives no pool size", () => {
    const html = renderToStaticMarkup(<KvGrid store={storeWith([[ev.hello()]])} selected={null} onSelect={() => {}} />);
    expect(html).toContain("no pool size yet");
  });
});

describe("RequestsTable selection", () => {
  it("marks the selected request's row", () => {
    const store = storeWith([[ev.hello(), ev.arrived(0, "a"), ev.arrived(0, "b"), ev.admitted(0, "a"), ev.admitted(0, "b")]]);
    const html = renderToStaticMarkup(<RequestsTable store={store} selected="b" onSelect={() => {}} />);
    expect(html).toContain('<tr data-row="a">');
    expect(html).toContain('<tr data-row="b" data-selected="true">');
  });
});
