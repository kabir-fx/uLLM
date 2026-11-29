import type { KvSnapshot } from "./contracts/telemetry";

/** `BLOCK_*` in `ullm/telemetry/events.py`. */
const FREE = 0;
const CACHED = 1;
const SHARED = 2;
const OWNED_BASE = 3;
const MAX_PITCH = 16;

/** The newest `kv.snapshot`, decoded once: one state byte per block. */
export interface KvPool {
  owners: readonly string[];
  states: Uint8Array;
}

export type Block = { kind: "free" } | { kind: "cached" } | { kind: "shared" } | { kind: "owned"; owner: string };

export interface PoolCounts {
  free: number;
  cached: number;
  shared: number;
  owned: number;
  /** Blocks each request owns alone; a shared block names no owner (decision 0022). */
  byOwner: Map<string, number>;
}

export interface GridLayout {
  /** Pixels from one square's left edge to the next. */
  pitch: number;
  columns: number;
  rows: number;
}

export function decodeSnapshot(snapshot: KvSnapshot): KvPool {
  const raw = atob(snapshot.states);
  const states = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) states[i] = raw.charCodeAt(i);
  return { owners: snapshot.owners, states };
}

/** The pool before its first snapshot: every block free, as the engine starts it. */
export function idlePool(numBlocks: number): KvPool {
  return { owners: [], states: new Uint8Array(numBlocks) };
}

export function blockOf(pool: KvPool, block: number): Block {
  const state = pool.states[block]!;
  if (state === FREE) return { kind: "free" };
  if (state === CACHED) return { kind: "cached" };
  if (state === SHARED) return { kind: "shared" };
  return { kind: "owned", owner: pool.owners[state - OWNED_BASE]! };
}

export function poolCounts(pool: KvPool): PoolCounts {
  const counts: PoolCounts = { free: 0, cached: 0, shared: 0, owned: 0, byOwner: new Map() };
  const owned = new Array<number>(pool.owners.length).fill(0);
  for (const state of pool.states) {
    if (state === FREE) counts.free++;
    else if (state === CACHED) counts.cached++;
    else if (state === SHARED) counts.shared++;
    else owned[state - OWNED_BASE]!++;
  }
  pool.owners.forEach((rid, i) => {
    counts.owned += owned[i]!;
    counts.byOwner.set(rid, owned[i]!);
  });
  return counts;
}

/** The largest square, up to `MAX_PITCH`, at which every block fits; else one pixel each, clipped. */
export function gridLayout(numBlocks: number, width: number, height: number): GridLayout {
  for (let pitch = MAX_PITCH; pitch >= 1; pitch--) {
    const columns = Math.floor(width / pitch);
    if (columns > 0 && columns * Math.floor(height / pitch) >= numBlocks) {
      return { pitch, columns, rows: Math.ceil(numBlocks / columns) };
    }
  }
  const columns = Math.max(1, Math.floor(width));
  return { pitch: 1, columns, rows: Math.ceil(numBlocks / columns) };
}

/** The block whose square holds the point, row by row from the top left; null off the grid. */
export function blockAt(layout: GridLayout, numBlocks: number, x: number, y: number): number | null {
  const column = Math.floor(x / layout.pitch);
  const row = Math.floor(y / layout.pitch);
  if (x < 0 || y < 0 || column >= layout.columns) return null;
  const block = row * layout.columns + column;
  return block < numBlocks ? block : null;
}

/** A colour index from the request id alone, so a request keeps its colour while owners come and go. */
export function ownerColour(rid: string, colours: number): number {
  let hash = 2166136261;
  for (let i = 0; i < rid.length; i++) hash = Math.imul(hash ^ rid.charCodeAt(i), 16777619);
  return (hash >>> 0) % colours;
}
