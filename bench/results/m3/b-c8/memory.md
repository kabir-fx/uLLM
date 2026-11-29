# KV memory: m3-b-c8, concurrency 8, DISCARDED

From each uLLM chunk's recording, inside the client's measured span. E8 waste is the unwritten slots in each row's last block over the slots of the blocks in use, at each `kv.snapshot`. Padding is the working tensor's share of slots no token fills, at each decode step: every row is padded to the longest, rounded up to 256. Store and working tensor are the most KV each held at once, at 114,688 bytes per token; both come from the engine's state, not from a memory reading. The peak footprint is measured: `phys_footprint_peak` after each chunk, weights and everything else included.

| Engine | Blocks | E8 waste p50, max | Padding p50, max | Store GiB | Working tensor GiB | Peak footprint GiB, max |
|---|---|---|---|---|---|---|
| ullm-cache-off | 10 | 0.25%, 0.46% | 4.92%, 11.01% | 2.82 | 3.06 | 12.84 |
| ullm-cache-off-twin | 10 | 0.25%, 0.46% | 4.92%, 11.01% | 2.82 | 3.06 | 12.52 |
| ullm-cache-on | 10 | 1.45%, 2.75% | 4.80%, 11.03% | 0.55 | 3.06 | 5.92 |
