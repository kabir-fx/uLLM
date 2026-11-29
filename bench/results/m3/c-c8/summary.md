# VALID: m3-c-c8, concurrency 8

- Baseline `ullm` and its twin; engines . One server per chunk.
- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 600 s; seed 0.
- Commit `c299a61f70e6`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 13 probes: charging in 1, lid open in 13.

## Gates

- **Conditions**: passed. 1175 clock samples, 13 probes on AC.
- **Liveness**: passed. 6 of 6 blocks, ended completed; 0 of 672 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: ullm 11.5/12.5, ullm-twin 10.1/12.5; swap grew 0.25 MB above the first probe's.
- **Twin**: passed. Sustained 0.9829 (limit 0.03).

## Regimes

Peak 0, Sustained 5, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm-twin | 0.967 [0.901, 0.993], 240/5 | 0.983 [0.924, 1.003], 240/5 | 0.987 [0.921, 1.004], 240/5 | 1.055 [0.945, 1.125], 5/5 |
| floor | ±0.099 | ±0.076 | ±0.079 | ±0.125 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| ullm | 240 | 75.2, 8746.2, 13046.5 [12227.0, 13784.7] | 22.8, 58.4, 83.2 [80.4, 88.5] | 4477.8, 18224.6, 20685.1 [19932.8, 21719.8] | 928 MHz 32%, 1056 MHz 26%, 796 MHz 15% |
| ullm-twin | 240 | 70.8, 8415.6, 12081.2 [11429.2, 14807.4] | 22.4, 56.5, 81.3 [74.3, 92.0] | 4358.4, 18109.7, 19880.8 [19286.0, 22064.5] | 1056 MHz 44%, 1170 MHz 25%, 928 MHz 11% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm | 7937 | 16.19% | 11.53 |
| ullm-twin | 7023 | 15.78% | 10.10 |
