# DISCARDED: m3-c-c8-mlx, concurrency 8

- Baseline `ullm` and its twin; engines `mlx-lm-batched-no-cache`. One server per chunk.
- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 0 s; seed 0.
- Commit `0aed4c2e1d63`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 4 probes: charging in 0, lid open in 4.

## Gates

- **Conditions**: passed. 124 clock samples, 4 probes on AC.
- **Liveness**: FAILED. 0 of 1 blocks, ended failed request; 37 of 168 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: ullm 7.9/12.5, ullm-twin 11.1/12.5, mlx-lm-batched-no-cache 12.5/12.5; swap never grew.
- **Twin**: passed. Sustained 0.9926 (limit 0.03).

## Regimes

Peak 0, Sustained 1, Transition 0 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| mlx-lm-batched-no-cache | 2.064 no interval, 11/1, within noise | 0.950 no interval, 11/1, within noise | 0.973 no interval, 11/1, within noise | 0.341 no interval, 1/1, within noise |
| ullm-twin | 0.990 no interval, 48/1 | 0.993 no interval, 48/1 | 0.993 no interval, 48/1 | 1.009 no interval, 1/1 |
| floor | n/a | n/a | n/a | n/a |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| ullm | 48 | 73.9, 8223.5, 12051.3 | 21.8, 52.9, 77.6 | 4284.7, 16517.4, 18978.7 | 1056 MHz 36%, 928 MHz 35%, 796 MHz 9% |
| ullm-twin | 48 | 70.3, 8298.9, 12150.4 | 21.5, 52.9, 77.9 | 4073.1, 16594.5, 19040.6 | 1056 MHz 45%, 928 MHz 33%, 796 MHz 7% |
| mlx-lm-batched-no-cache | 48 | 252.2, 664.3, 664.3 | 20.8, 90.4, 90.4 | 3629.1, 21457.7, 21457.7 | 928 MHz 55%, 1056 MHz 24%, 796 MHz 6% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm | 6828 | 15.46% | 7.92 |
| ullm-twin | 6917 | 15.77% | 11.11 |
| mlx-lm-batched-no-cache | 5441 | 57.95% | 12.49 |
