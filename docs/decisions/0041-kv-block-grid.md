# 0041: The KV block grid: engine snapshots at most 15 a second on a change, workloads B and C, two recorded replays

**Status:** accepted · **Task:** M3-T8 (T5, B2)

## Context

T5 asks for one square per block from `kv.snapshot`: owned (coloured by request), shared (ref count above 1), Cached, free; hover shows the owner, and selecting a request highlights its blocks. Contract v1 already defines the event (decision 0003): `owners` lists request ids, and `states` is base64 with one byte per block, 0 free, 1 Cached, 2 shared, `3 + i` owned by `owners[i]` alone. Until this task only `ullm.telemetry.synthetic` emitted it (decision 0023, point 9). The terminal store already folded each snapshot into the requests table's `blocks` column (decision 0022). M3-T6 added the preempted state and the cache-hit column, the rest of T5. The default pool is 2,560 blocks (decision 0035), and the engine thread builds every event (rule 5). `bench/workloads/` held workload A only; M3-T9 benchmarks B and C.

## Decision

1. **`BlockManager.states()`** returns the C2 bytes and the `SeqId`s its owned bytes name, in table order. It starts from all zeros, marks each Cached block 1, then walks every table: a block with a ref count above 1 is 2, else `3 + i` for the table's owner index. A table that owns no block alone (all its blocks shared) is not an owner. The work is one pass over the Cached set and the blocks in use, not over the pool. `Scheduler.kv_states()` maps each `SeqId` to its running request's id. The Hypothesis state machine checks the bytes and owners against its own model after every operation.
2. **Cadence** (the author's choice): after a loop turn that ran a step, `Engine._emit_snapshot` builds the snapshot only when `SNAPSHOT_EVERY_MS` (1000 / 15) has passed since the last one on the telemetry clock, and emits it only when owners or bytes differ from the last one emitted. When no request is live it skips the wait: the engine is about to block on its queue, and the pool's last change (blocks back to Free or Cached) would otherwise show only after the next request. The engine starts from the idle pool, so no snapshot is emitted before the first allocation; `hello.kv.num_blocks` gives the terminal the all-free pool.
3. **`EngineConfig.max_num_seqs` is at most `MAX_OWNERS` (253).** Every running row can own blocks alone, and a snapshot can name at most 253 owners, so a larger value could not be encoded. Refusing it at construction makes the overflow impossible rather than checked on the engine thread.
4. **Lane B changes `ullm.core`** (the author's choice). The event is in contract v1, so no contract changes; the pull request asks Lane A to look at `block_manager.py`, `scheduler.py` and `engine.py`.
5. **Terminal.** `TelemetryStore.kv` holds the newest snapshot, decoded once into a `Uint8Array` (`kv.ts`); each `hello` resets it to an all-free pool of `hello.kv.num_blocks`, or null when that is null. `gridLayout` picks the largest square pitch up to 16 px at which every block fits; `drawKvGrid` draws blocks one colour at a time. Owned blocks take one of ten `--kv-owner-*` colours, from an FNV-1a hash of the request id, so a request keeps its colour while others come and go; two requests can share a colour, and the hover readout names the owner. `StoreCanvas` takes a `view` (`selected`, `hovered`) and redraws when it changes. A click on a requests-table row, or on an owned block, selects that request; the grid then dims every block it does not own alone. A shared block names no owner (decision 0022), so a selected request's shared prefix is dimmed with the others.
6. **Workloads B and C** (the author's choice: this task builds them; M3-T9 benchmarks them). `bench/make_workload_bc.py` reads UltraChat at workload A's pinned revision in file order, and uses no dialogue twice. B: 64 requests, each one system prompt of first assistant answers that renders alone to 3,000 to 3,500 tokens, then a distinct first user turn rendering alone to 20 to 300 tokens. C: 48 such short questions, with one prompt at index 16 of whole UltraChat turns after a summary instruction, rendering to 7,900 to 8,192 tokens. Outputs are 50 to 300 tokens from `random.Random(0)`. One source keeps `Workload.source` single and workload A's file and hash unchanged.
7. **`make kv-grid-runs`** runs each workload once through `bench.run` at concurrency 8, no warm-up, against `ullm serve --record`, with the defaults (prefix cache on, 2,560 blocks), outside the tree, and then moves both into `bench/results/m3/kv-grid-{b,c}/`, as `make evals-quant` does (decision 0040, point 5). `terminal/fixtures/runs/` holds byte copies, and `runs.test.ts` holds them equal and labels them from `env.json`. Workload B's run is the hosted replay's default (the author's choice): it shows the shared prefix. `make demo-gif` remade the README's GIF from it.

## Alternatives considered

- **A snapshot every step.** Exact per step, but up to the step rate in builds and bytes, most of which the 15-a-second hub never shows. Lost on 2.
- **Coalesce in the hub.** The hub could keep only the newest snapshot per flush, but the engine thread would still build one per step. Lost on 2.
- **A dirty counter in `BlockManager`** instead of comparing bytes. Every mutating method would have to bump it, a new invariant; comparing at most 15 snapshots a second is cheaper to keep right. Lost on 1.
- **A separate Lane A task for the emission.** Slower for the grid with no gain in safety: the change is small and property-tested. Lost on 4.
- **`Workload.sources` as a list**, to build B's system prompt from WikiText-2. It rewrites `a.json` and changes its hash, which committed sessions record. Lost on 6.

## Consequences

- Every trace from `ullm serve` and `ullm sim` now carries `kv.snapshot`; `check_trace` already checks that each owner is admitted and that the block count matches `hello`.
- `--telemetry off` drops the events, but the engine still builds up to 15 snapshots a second.
- M3-T9 benchmarks workloads B and C from these files. `bench.plan` puts the longest leftover requests into the warm-up pool, so C's long prompt needs its own plan there.
- `b.json` repeats the system prompt in all 64 requests (1.1 MB); the schema has no shared-prefix field.
- `make terminal-perf` now writes `bench/results/m3/terminal-perf/`, measured with the grid drawn (claims 28 and 29); `bench/results/m2/terminal-perf/` stays as the run before it.
- A trace from before this task has no snapshots: the grid shows the idle pool from `hello`, or "no pool size yet" for traces older than M3-T4.
