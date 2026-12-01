# VALID: m6-d, concurrency 8

- Baseline `ullm-cache-off` and its twin; engines `ullm-cache-on`. One server per chunk.
- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 600 s; seed 0.
- Commit `d209ec253495`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 24%, Low Power Mode False. Over 10 probes: charging in 4, lid open in 10.

## Gates

- **Conditions**: passed. 9470 clock samples, 10 probes on AC.
- **Liveness**: passed. 3 of 3 blocks, ended completed; 0 of 270 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: ullm-cache-off 8.7/12.5, ullm-cache-off-twin 8.8/12.5, ullm-cache-on 8.9/12.5; swap never grew.
- **Twin**: passed. Peak 1.0003 (limit 0.005).

## Regimes

Peak 3, Sustained 0, Transition 0 blocks. Transition blocks are in raw.jsonl and in no table.

## Peak

Ratio to `ullm-cache-off`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm-cache-on | 0.250 [0.249, 0.262], 48/3 | 1.008 [1.005, 1.017], 45/3 | 0.432 [0.412, 0.435], 66/3 | 1.007 [1.003, 1.007], 3/3 |
| ullm-cache-off-twin | 1.001 [1.000, 1.002], 48/3 | 1.000 [1.000, 1.000], 45/3 | 1.001 [1.001, 1.002], 66/3 | 1.000 [1.000, 1.000], 3/3 |
| floor | ±0.002 | ±0.000 | ±0.002 | ±0.000 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| ullm-cache-off | 66 | 6550.5, 14010.5, 14023.1 [14010.5, 14023.1] | 28.2, 398.8, 399.3 [398.8, 399.3] | 7168.6, 20525.6, 23413.6 [23210.7, 23413.6] | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 1% |
| ullm-cache-off-twin | 66 | 6606.8, 14021.6, 14034.1 [14021.6, 14034.1] | 28.1, 399.8, 401.4 [399.8, 401.4] | 7186.7, 20544.7, 23289.1 [23193.3, 23289.1] | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 1% |
| ullm-cache-on | 66 | 631.8, 7903.7, 7949.7 [7903.7, 7949.7] | 28.5, 310.2, 345.4 [310.2, 345.4] | 3239.3, 10455.3, 15318.3 [14499.8, 15318.3] | 1470 MHz 96%, 338 MHz 3%, 1338 MHz 0% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm-cache-off | 7157 | 45.95% | 8.67 |
| ullm-cache-off-twin | 7161 | 46.12% | 8.83 |
| ullm-cache-on | 5328 | 31.41% | 8.94 |
