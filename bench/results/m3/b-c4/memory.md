# KV memory: m3-b-c4, concurrency 4, VALID

From each uLLM chunk's recording, inside the client's measured span. E8 waste is the unwritten slots in each row's last block over the slots of the blocks in use, at each `kv.snapshot`. Padding is the working tensor's share of slots no token fills, at each decode step: every row is padded to the longest, rounded up to 256. Store and working tensor are the most KV each held at once, at 114,688 bytes per token; both come from the engine's state, not from a memory reading. The peak footprint is measured: `phys_footprint_peak` after each chunk, weights and everything else included. The prefix hit rate is the prompt tokens the cache served over all prompt tokens, for requests admitted in the span; max rows is the most rows in one decode step. One row per regime: Transition blocks are in no row (decision 0016).

| Engine | Regime | Blocks | E8 waste p50, max | Padding p50, max | Store GiB | Working tensor GiB | Peak footprint GiB, max | Prefix hit rate | Max rows |
|---|---|---|---|---|---|---|---|---|---|
| ullm-cache-off | Sustained | 20 | 0.27%, 0.46% | 4.05%, 10.82% | 1.43 | 1.53 | 5.66 | 0.00% | 4 |
| ullm-cache-off-twin | Sustained | 20 | 0.28%, 0.47% | 4.05%, 10.82% | 1.43 | 1.53 | 5.41 | 0.00% | 4 |
| ullm-cache-on | Sustained | 20 | 0.91%, 1.55% | 4.06%, 11.15% | 0.47 | 1.53 | 4.49 | 99.18% | 4 |
