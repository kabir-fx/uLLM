# M3-T8: KV block grid and recorded runs of workloads B and C

**State:** DONE at `36d8016`. Type `/ship` to open the pull request.
**Decision record:** [0041](../decisions/0041-kv-block-grid.md) (the full design, for agents) · **Spec:** roadmap M3-T8 (T5), with B2 for the workloads

## The goal

The terminal shows each KV block as one square: free, Cached, shared, or owned by one request. You can replay real runs of workloads B and C. The grid shows the shared prefix and the long prefill.

## The problem

- The engine does not emit `kv.snapshot`. Only the synthetic traces have it (decision 0023, item 9).
- The pool has 2,560 blocks by default. The engine thread must build each snapshot without a block on telemetry (rule 5).
- `bench/workloads/` has workload A only. M3-T9 benchmarks B and C, so this slice makes them, as you chose.
- Byte `3 + i` names one owner. A shared block names no owner (decision 0003). So a selected request shows only the blocks that it owns alone.
- The requests table already has the preempted tab and the cache-hit column from M3-T6.

## How it works

```
BlockManager.states() ──► Scheduler.kv_states() ──► Engine._emit_snapshot()
   one byte per block        SeqId to rid                at most 15 a second, only on a change
                                                             │ kv.snapshot
                                                             ▼
                                   Bus ─► Hub ─► /telemetry/stream and --record
                                                             │
                                                             ▼
                      TelemetryStore.kv ──► drawKvGrid() ──► KvGrid panel (canvas)
                                                 ▲
                         hover and the selected request (table row or block click)
```

1. `src/ullm/core/block_manager.py`, `BlockManager.states`: the C2 bytes and the owner of each owned block. It reads the tables, the ref counts and the Cached set.
2. `src/ullm/core/engine.py`, `Engine`: after a loop turn, it emits a snapshot if the bytes changed. It waits one fifteenth of a second between two snapshots. Before it waits for work, it emits the last change at once.
3. `src/ullm/core/engine.py`, `EngineConfig`: `max_num_seqs` is at most 253, because one snapshot names at most 253 owners.
4. `terminal/src/kv.ts`: the square size, the block under the pointer, and the colour of each block.
5. `terminal/src/ui/KvGrid.tsx`: the panel. It shows the owner of the block under the pointer, and highlights the selected request.
6. `bench/make_workload_bc.py`: workloads B and C from UltraChat, with uLLM's tokenizer.
7. `make kv-grid-runs`: records B and C on the real model into `bench/results/m3/`. The hosted replay bundles exact copies.

## What you get at the end

- `make terminal-hosted`, then open the build. It opens on the workload B replay, and the KV grid shows 194 shared blocks.
- Hover a square to see its owner. Click a row in the requests table to dim the blocks of all other requests.
- `make kv-grid-runs` records the two runs again on your Mac.
- The README GIF now shows the workload B replay.

New tests:

- `tests/property/test_block_manager.py`: the snapshot bytes match the model after every operation.
- `tests/unit/test_engine.py`: the snapshot owners, the rate limit, the idle snapshot, and the owner of each block.
- `tests/unit/test_telemetry_hub.py`: a late reader gets the newest snapshot after `hello`.
- `terminal/src/kv.test.ts`, `draw.test.ts`, `KvGrid.test.tsx`, `e2e/kv-grid.spec.ts`: the grid, hover and selection.
- `tests/unit/test_workload_bc.py`: the shapes of workloads B and C.

What you do not get yet: the B and C benchmarks. M3-T9 brings them.

## Where this puts the project

```
M3  T1 █  T2 █  T3 █  T4 █  T5 █  T6 █  T7 █  T8 ▓  T9 ░
```

After this slice, M3-T9 can benchmark workloads B and C.

## Choices the agent made

You chose three things. This slice makes workloads B and C. The engine emits at most 15 snapshots a second, and only on a change. Lane B changes `ullm.core`, and the pull request asks Lane A to look.

## What can go wrong

- Two requests can get the same colour. The hover readout names the owner.
- A shared block names no owner. So a selected request does not show its shared prefix.
- With `--telemetry off`, the engine still builds up to 15 snapshots a second.
- The table rows and the grid do not take keyboard selection.

## Words

| Word | Meaning |
|---|---|
| snapshot | One `kv.snapshot` event: one byte for each block in the pool. |
| owner | The one request that holds a block with a ref count of 1. |

## Result

DONE. Proof VERIFIED at `42b0d53` by the verifier: 8 claims on the real model and in Chromium, with two break tests. Review NOT READY at `42b0d53` on three Required findings, fixed in `4bf7ee6` to `36d8016`. The scoped re-check is READY at `36d8016`. `make ci` passed at `36d8016`.

The review found three bugs:

- The rate limit counted only emitted snapshots, not built ones.
- A tab opened late showed an empty pool.
- No test checked the owner of each block.

Changes against the plan: you chose workload B as the hosted default and a new GIF. `make terminal-perf` now writes to `bench/results/m3/`.

Not proven: live mode in a browser that opens during a run.

Read these yourself:

- `src/ullm/core/engine.py:301`: the rate limit and the idle snapshot.
- `src/ullm/telemetry/bus.py:96`: the snapshot replay to a late reader.
- `src/ullm/core/block_manager.py:116`: the owner index of each table.
