# DISCARDED: m3-b-c8, concurrency 8

- Baseline `ullm-cache-off` and its twin; engines `ullm-cache-on`, `mlx-lm-batched-no-cache`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `8b92bdb57ed2` (dirty tree). Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 41 probes: charging in 0, lid open in 41.

## Gates

- **Conditions**: passed. 5343 clock samples, 41 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 1280 requests failed; 0 prompt lengths differ.
- **Memory**: FAILED. ullm-cache-off peaked at 12.84 GB, over 12.5; ullm-cache-off-twin peaked at 12.52 GB, over 12.5; swap grew 1206.13 MB above the first probe's.
- **Twin**: passed. Sustained 1.0013 (limit 0.03).

## Regimes

Peak 0, Sustained 10, Transition 0 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm-cache-off`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm-cache-on | 0.091 [0.083, 0.102], 240/10 | 0.461 [0.390, 0.489], 240/10 | 0.392 [0.331, 0.433], 240/10 | 2.425 [2.232, 2.926], 10/10 |
| mlx-lm-batched-no-cache | 1.693 [1.417, 2.145], 240/10 | 0.954 [0.839, 1.037], 240/10, within noise | 1.102 [1.022, 1.267], 240/10 | 0.884 [0.817, 0.964], 10/10 |
| ullm-cache-off-twin | 1.007 [0.976, 1.063], 240/10 | 1.001 [0.956, 1.100], 240/10 | 1.006 [0.968, 1.065], 240/10 | 0.996 [0.944, 1.047], 10/10 |
| floor | ±0.063 | ±0.100 | ±0.065 | ±0.056 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| ullm-cache-off | 240 | 3390.8, 16429.0, 21106.0 [18596.7, 24342.1] | 165.9, 266.8, 309.1 [282.7, 313.2] | 28916.5, 61513.2, 79363.2 [63504.9, 84282.7] | 618 MHz 33%, 796 MHz 19%, 338 MHz 17% |
| ullm-cache-off-twin | 240 | 3542.3, 18477.6, 23128.9 [20346.4, 25576.3] | 172.4, 283.6, 327.6 [289.6, 420.7] | 29846.8, 65874.3, 79895.0 [71920.4, 85877.2] | 618 MHz 37%, 796 MHz 18%, 338 MHz 17% |
| ullm-cache-on | 240 | 300.3, 851.3, 1231.6 [883.2, 1508.4] | 69.4, 99.8, 105.8 [83.6, 108.0] | 10535.3, 22901.6, 27738.9 [21657.8, 27998.4] | 618 MHz 41%, 796 MHz 30%, 338 MHz 15% |
| mlx-lm-batched-no-cache | 240 | 5588.7, 25209.6, 28004.4 [23112.9, 28004.9] | 148.4, 254.4, 287.9 [273.9, 304.1] | 32074.0, 67414.0, 80167.1 [70585.0, 96566.8] | 618 MHz 37%, 796 MHz 25%, 928 MHz 13% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm-cache-off | 20991 | 73.49% | 12.84 |
| ullm-cache-off-twin | 22190 | 74.02% | 12.52 |
| ullm-cache-on | 1619 | 28.57% | 5.92 |
| mlx-lm-batched-no-cache | 6438 | 69.57% | 11.59 |
