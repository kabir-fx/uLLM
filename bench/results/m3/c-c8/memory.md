# KV memory: m3-c-c8, concurrency 8, VALID

From each uLLM chunk's recording, inside the client's measured span. E8 waste is the unwritten slots in each row's last block over the slots of the blocks in use, at each `kv.snapshot`. Padding is the working tensor's share of slots no token fills, at each decode step: every row is padded to the longest, rounded up to 256. Store and working tensor are the most KV each held at once, at 114,688 bytes per token; both come from the engine's state, not from a memory reading. The peak footprint is measured: `phys_footprint_peak` after each chunk, weights and everything else included.

| Engine | Blocks | E8 waste p50, max | Padding p50, max | Store GiB | Working tensor GiB | Peak footprint GiB, max |
|---|---|---|---|---|---|---|
| ullm | 6 | 5.10%, 28.47% | 63.70%, 89.01% | 1.41 | 4.38 | 11.53 |
| ullm-twin | 6 | 5.11%, 28.12% | 63.70%, 89.01% | 1.41 | 4.38 | 10.10 |
