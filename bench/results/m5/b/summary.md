# VALID: m5-b, concurrency 4

- Baseline `round-robin` and its twin; engines `prefix`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `a06fde869fbe`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 67%, Low Power Mode False. Over 31 probes: charging in 8, lid open in 31.

## Gates

- **Conditions**: passed. 2959 clock samples, 31 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 960 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: round-robin 7.9/12.5, round-robin-twin 7.6/12.5, prefix 6.5/12.5; swap never grew.
- **Twin**: passed. Sustained 0.9768 (limit 0.03).

## Regimes

Peak 0, Sustained 9, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `round-robin`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| prefix | 0.764 [0.731, 0.809], 216/9 | 0.789 [0.758, 0.814], 216/9 | 0.795 [0.762, 0.819], 216/9 | 1.240 [1.185, 1.366], 9/9 |
| round-robin-twin | 0.969 [0.949, 0.994], 216/9 | 0.977 [0.956, 1.005], 216/9 | 0.974 [0.957, 1.011], 216/9 | 1.029 [1.000, 1.051], 9/9 |
| floor | ±0.051 | ±0.044 | ±0.043 | ±0.051 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| round-robin | 216 | 281.0, 400.5, 429.9 [409.6, 561.2] | 56.5, 67.5, 69.4 [66.7, 70.9] | 8801.6, 15706.9, 17534.7 [16363.6, 19329.8] | 618 MHz 52%, 796 MHz 28%, 338 MHz 9% |
| round-robin-twin | 216 | 273.5, 390.2, 405.2 [390.9, 440.2] | 55.1, 65.1, 67.8 [65.7, 68.4] | 8317.8, 15031.4, 17063.3 [15927.3, 18585.5] | 618 MHz 52%, 796 MHz 29%, 338 MHz 10% |
| prefix | 216 | 215.5, 380.5, 491.7 [449.8, 528.5] | 44.9, 50.3, 53.6 [49.4, 56.8] | 7089.1, 12607.6, 14320.5 [12927.7, 14494.6] | 796 MHz 40%, 618 MHz 30%, 928 MHz 22% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| round-robin | 556 | 8.58% | 7.86 |
| round-robin-twin | 539 | 8.39% | 7.63 |
| prefix | 553 | 12.81% | 6.48 |
