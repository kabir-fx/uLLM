import { useMemo, useState } from "react";
import { blockAt, blockOf, gridLayout, poolCounts, type Block } from "../kv";
import type { TelemetryStore } from "../store";
import { drawKvGrid, type KvView } from "./draw";
import { int } from "./format";
import { Key } from "./Panels";
import { StoreCanvas, type Draw } from "./StoreCanvas";

const kvGrid: Draw<KvView> = (pen, store, width, height, palette, view) => {
  if (store.kv === null) return pen.clearRect(0, 0, width, height);
  drawKvGrid(pen, store.kv, gridLayout(store.kv.states.length, width, height), width, height, palette, view);
};

/** T5: one square per block of the newest `kv.snapshot`. A click on an owned block selects its owner. */
export function KvGrid({
  store,
  selected,
  onSelect,
}: {
  store: TelemetryStore;
  selected: string | null;
  onSelect: (rid: string | null) => void;
}) {
  const [hovered, setHovered] = useState<number | null>(null);
  const view = useMemo<KvView>(() => ({ selected, hovered }), [selected, hovered]);
  const pool = store.kv;
  const counts = pool && poolCounts(pool);
  const at = (e: React.MouseEvent<HTMLCanvasElement>): number | null => {
    if (pool === null) return null;
    const box = e.currentTarget.getBoundingClientRect();
    const layout = gridLayout(pool.states.length, e.currentTarget.clientWidth, e.currentTarget.clientHeight);
    return blockAt(layout, pool.states.length, e.clientX - box.left, e.clientY - box.top);
  };
  const block = pool && hovered !== null && hovered < pool.states.length ? blockOf(pool, hovered) : null;

  return (
    <section className="panel kv" aria-label="KV block grid">
      <h2>
        KV blocks{" "}
        <span className="dim">
          {counts
            ? `${int(counts.owned)} owned · ${int(counts.shared)} shared · ${int(counts.cached)} cached · ${int(counts.free)} free`
            : "no pool size yet"}
        </span>
        <Key name="kv-owned" label="owned" />
        <Key name="kv-shared" label="shared" />
        <Key name="kv-cached" label="cached" />
        <Key name="kv-free" label="free" />
        <span className="readout" data-readout>
          {block !== null
            ? `block ${int(hovered)}: ${describe(block)}`
            : selected !== null
              ? `${selected} owns ${int(counts?.byOwner.get(selected) ?? 0)} blocks alone`
              : ""}
        </span>
      </h2>
      <StoreCanvas
        store={store}
        draw={kvGrid}
        view={view}
        onMouseMove={(e) => setHovered(at(e))}
        onMouseLeave={() => setHovered(null)}
        onClick={(e) => {
          const i = at(e);
          const clicked = pool && i !== null ? blockOf(pool, i) : null;
          onSelect(clicked?.kind === "owned" && clicked.owner !== selected ? clicked.owner : null);
        }}
      />
    </section>
  );
}

function describe(block: Block): string {
  switch (block.kind) {
    case "owned":
      return `owned by ${block.owner}`;
    case "shared":
      return "shared by more than one request";
    case "cached":
      return "cached, held by no request";
    case "free":
      return "free";
  }
}
