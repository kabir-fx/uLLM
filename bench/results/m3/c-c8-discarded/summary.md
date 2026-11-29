# DISCARDED: m3-c-c8, concurrency 8

- Baseline `ullm` and its twin; engines . One server per chunk.
- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 600 s; seed 0.
- Commit `2d9265e6fdd1`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 13 probes: charging in 0, lid open in 13.

## Gates

- **Conditions**: passed. 1184 clock samples, 13 probes on AC.
- **Liveness**: passed. 6 of 6 blocks, ended completed; 0 of 672 requests failed; 0 prompt lengths differ.
- **Memory**: FAILED. swap grew 257.56 MB above the first probe's.
- **Twin**: passed. Sustained 0.9769 (limit 0.03).

## Regimes

Peak 0, Sustained 5, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm-twin | 0.951 [0.899, 0.978], 240/5 | 0.977 [0.925, 1.010], 240/5 | 0.977 [0.921, 1.000], 240/5 | 1.032 [1.008, 1.123], 5/5 |
| floor | ±0.101 | ±0.075 | ±0.079 | ±0.123 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| ullm | 240 | 76.6, 9909.7, 14555.8 [12745.3, 15039.8] | 23.1, 62.8, 92.4 [83.5, 93.2] | 4544.2, 19682.7, 22435.5 [21750.7, 22488.5] | 796 MHz 36%, 928 MHz 33%, 618 MHz 13% |
| ullm-twin | 240 | 73.4, 8729.7, 13700.0 [10832.5, 14806.8] | 22.9, 59.6, 87.6 [76.0, 91.7] | 4461.0, 18592.6, 21794.7 [18622.4, 22167.9] | 928 MHz 28%, 796 MHz 25%, 1056 MHz 12% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm | 9485 | 17.85% | 11.59 |
| ullm-twin | 9281 | 16.21% | 11.13 |
