import { describe, expect, it } from "vitest";
import { blockAt, blockOf, decodeSnapshot, gridLayout, idlePool, ownerColour, poolCounts } from "./kv";
import type { KvSnapshot } from "./contracts/telemetry";
import * as ev from "./testing/events";

function snapshot(owners: string[], bytes: number[]) {
  return decodeSnapshot(ev.snapshot(0, owners, bytes) as KvSnapshot);
}

describe("decodeSnapshot and blockOf", () => {
  it("reads free, Cached, shared and owned bytes, naming the owner of an owned block", () => {
    const pool = snapshot(["a", "b"], [0, 1, 2, 3, 4, 3]);
    expect([0, 1, 2, 3, 4, 5].map((i) => blockOf(pool, i))).toEqual([
      { kind: "free" },
      { kind: "cached" },
      { kind: "shared" },
      { kind: "owned", owner: "a" },
      { kind: "owned", owner: "b" },
      { kind: "owned", owner: "a" },
    ]);
  });

  it("counts each kind, and the blocks each owner holds alone", () => {
    const counts = poolCounts(snapshot(["a", "b"], [0, 1, 2, 3, 4, 3, 0]));
    expect(counts).toEqual({ free: 2, cached: 1, shared: 1, owned: 3, byOwner: new Map([["a", 2], ["b", 1]]) });
  });

  it("gives an idle pool of free blocks before the first snapshot", () => {
    const pool = idlePool(3);
    expect(poolCounts(pool)).toMatchObject({ free: 3, owned: 0 });
  });
});

describe("gridLayout", () => {
  it("takes the largest square that fits every block", () => {
    // 2,560 blocks in 600 x 200: a pitch of 6 gives 100 x 33 = 3,300; 7 gives 85 x 28 = 2,380.
    expect(gridLayout(2560, 600, 200)).toEqual({ pitch: 6, columns: 100, rows: 26 });
  });

  it("caps the square for a small pool", () => {
    expect(gridLayout(4, 600, 200).pitch).toBe(16);
  });

  it("falls back to one pixel a block when even that does not fit", () => {
    expect(gridLayout(100, 5, 5)).toEqual({ pitch: 1, columns: 5, rows: 20 });
  });
});

describe("blockAt", () => {
  const layout = gridLayout(10, 64, 48); // pitch 16: 4 columns, 3 rows

  it("maps a point to the block under it, row by row", () => {
    expect(layout).toEqual({ pitch: 16, columns: 4, rows: 3 });
    expect(blockAt(layout, 10, 0, 0)).toBe(0);
    expect(blockAt(layout, 10, 17, 0)).toBe(1);
    expect(blockAt(layout, 10, 1, 17)).toBe(4);
  });

  it("finds no block past the last one or outside the grid", () => {
    expect(blockAt(layout, 10, 40, 40)).toBeNull(); // row 2, column 2 is block 10
    expect(blockAt(layout, 10, 70, 0)).toBeNull();
    expect(blockAt(layout, 10, -1, 0)).toBeNull();
  });
});

describe("ownerColour", () => {
  it("gives a request the same colour in every snapshot", () => {
    expect(ownerColour("r1-7", 10)).toBe(ownerColour("r1-7", 10));
    expect(ownerColour("r1-7", 10)).toBeGreaterThanOrEqual(0);
    expect(ownerColour("r1-7", 10)).toBeLessThan(10);
  });

  it("spreads neighbouring ids over the colours", () => {
    const colours = new Set(Array.from({ length: 8 }, (_, i) => ownerColour(`r1-${i}`, 10)));
    expect(colours.size).toBeGreaterThanOrEqual(5);
  });
});
