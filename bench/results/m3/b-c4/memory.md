# KV memory: m3-b-c4, concurrency 4, VALID

From each uLLM chunk's recording, inside the client's measured span. E8 waste is the unwritten slots in each row's last block over the slots of the blocks in use, at each `kv.snapshot`. Padding is the working tensor's share of slots no token fills, at each decode step: every row is padded to the longest, rounded up to 256. Store and working tensor are the most KV each held at once, at 114,688 bytes per token; both come from the engine's state, not from a memory reading. The peak footprint is measured: `phys_footprint_peak` after each chunk, weights and everything else included.

| Engine | Blocks | E8 waste p50, max | Padding p50, max | Store GiB | Working tensor GiB | Peak footprint GiB, max |
|---|---|---|---|---|---|---|
| ullm-cache-off | 21 | 0.27%, 0.46% | 4.07%, 10.85% | 1.43 | 1.53 | 5.66 |
| ullm-cache-off-twin | 21 | 0.27%, 0.47% | 4.07%, 10.85% | 1.43 | 1.53 | 5.41 |
| ullm-cache-on | 21 | 0.91%, 1.55% | 4.08%, 11.18% | 0.47 | 1.53 | 4.49 |
