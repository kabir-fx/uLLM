# VALID: m7-c-c8, concurrency 8

- Baseline `ullm` and its twin; engines . One server per chunk.
- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 13 probes: charging in 0, lid open in 13.

## Gates

- **Conditions**: passed. 1549 clock samples, 13 probes on AC.
- **Liveness**: passed. 6 of 6 blocks, ended completed; 0 of 672 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: ullm 9.4/12, ullm-twin 9.6/12; swap never grew.
- **Twin**: passed. Sustained 0.9961 (limit 0.03).

## Regimes

Peak 0, Sustained 5, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm-twin | 0.993 [0.955, 1.011], 240/5 | 0.996 [0.959, 1.009], 240/5 | 0.996 [0.959, 1.010], 240/5 | 1.007 [0.984, 1.106], 5/5 |
| floor | ±0.045 | ±0.041 | ±0.041 | ±0.106 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| ullm | 240 | 112.3, 17292.5, 18351.6 [17889.0, 18877.0] | 42.6, 91.9, 107.0 [104.4, 112.0] | 9016.6, 28570.5, 33416.7 [32585.2, 34379.5] | 72% [72%, 73%] | 1170 MHz 44%, 1056 MHz 27%, 1278 MHz 17% |
| ullm-twin | 240 | 110.2, 15852.6, 18212.4 [17886.3, 18558.2] | 42.5, 91.6, 106.2 [99.3, 108.6] | 8685.3, 28488.0, 32989.5 [32774.4, 33530.8] | 73% [73%, 73%] | 1170 MHz 40%, 1056 MHz 23%, 1278 MHz 21% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm | 14071 | 19.55% | 9.37 |
| ullm-twin | 13842 | 19.16% | 9.64 |
