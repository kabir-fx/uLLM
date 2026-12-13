# VALID: m7-b-c8, concurrency 8

- Baseline `ullm-cache-off` and its twin; engines `ullm-cache-on`, `mlx-lm-batched-no-cache`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 66%, Low Power Mode False. Over 41 probes: charging in 5, lid open in 41.

## Gates

- **Conditions**: passed. 7918 clock samples, 41 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 1280 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: ullm-cache-off 8.6/12, ullm-cache-off-twin 8.6/12, ullm-cache-on 5.8/10, mlx-lm-batched-no-cache 9.4/14; swap grew 0.19 MB above the first probe's.
- **Twin**: passed. Sustained 0.9983 (limit 0.03).

## Regimes

Peak 0, Sustained 9, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm-cache-off`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm-cache-on | 0.054 [0.052, 0.055], 216/9 | 0.334 [0.320, 0.353], 216/9 | 0.280 [0.266, 0.301], 216/9 | 3.574 [3.251, 3.649], 9/9 |
| mlx-lm-batched-no-cache | 1.201 [1.178, 1.374], 216/9 | 0.975 [0.961, 0.987], 216/9 | 1.021 [1.014, 1.032], 216/9 | 0.980 [0.935, 0.988], 9/9 |
| ullm-cache-off-twin | 1.000 [0.995, 1.003], 216/9 | 0.998 [0.995, 1.003], 216/9 | 0.999 [0.996, 1.003], 216/9 | 1.002 [0.996, 1.008], 9/9 |
| floor | ±0.005 | ±0.005 | ±0.004 | ±0.008 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| ullm-cache-off | 216 | 5770.6, 35986.7, 40738.9 [39726.2, 41092.8] | 271.4, 415.2, 557.6 [426.1, 711.0] | 52666.1, 98059.7, 117937.9 [109370.7, 124694.6] | 0% [0%, 0%] | 928 MHz 38%, 1056 MHz 21%, 796 MHz 15% |
| ullm-cache-off-twin | 216 | 5751.0, 35923.3, 40853.2 [39978.7, 44270.3] | 268.8, 414.0, 604.8 [418.5, 707.9] | 52579.7, 98511.4, 117805.4 [110779.8, 124148.8] | 0% [0%, 0%] | 928 MHz 36%, 1056 MHz 21%, 796 MHz 15% |
| ullm-cache-on | 216 | 313.6, 1101.2, 1238.1 [1220.2, 1307.8] | 89.1, 98.5, 103.2 [96.8, 105.1] | 14308.1, 25584.7, 26841.5 [25845.9, 27223.6] | 4% [3%, 6%] | 928 MHz 43%, 1056 MHz 37%, 796 MHz 11% |
| mlx-lm-batched-no-cache | 216 | 11210.2, 42398.0, 42765.4 [42389.4, 42766.7] | 224.7, 353.4, 394.3 [350.7, 458.6] | 54395.5, 104701.6, 115046.8 [107269.3, 120173.7] | 0% [0%, 0%] | 928 MHz 38%, 1056 MHz 26%, 1170 MHz 12% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm-cache-off | 35590 | 78.13% | 8.61 |
| ullm-cache-off-twin | 38485 | 78.33% | 8.59 |
| ullm-cache-on | 1415 | 21.74% | 5.81 |
| mlx-lm-batched-no-cache | 25438 | 73.80% | 9.41 |
