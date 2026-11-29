# VALID: m3-b-c4, concurrency 4

- Baseline `ullm-cache-off` and its twin; engines `ullm-cache-on`, `mlx-lm-batched-no-cache`. One server per chunk.
- 12 prompts and 4 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `8b92bdb57ed2` (dirty tree). Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 37%, Low Power Mode False. Over 85 probes: charging in 48, lid open in 85.

## Gates

- **Conditions**: passed. 6478 clock samples, 85 probes on AC.
- **Liveness**: passed. 21 of 21 blocks, ended completed; 0 of 1344 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: ullm-cache-off 5.7/12.5, ullm-cache-off-twin 5.4/12.5, ullm-cache-on 4.5/12.5, mlx-lm-batched-no-cache 9.4/12.5; swap never grew.
- **Twin**: passed. Sustained 1.0015 (limit 0.03).

## Regimes

Peak 0, Sustained 20, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm-cache-off`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm-cache-on | 0.066 [0.063, 0.068], 240/20 | 0.528 [0.497, 0.552], 240/20 | 0.413 [0.382, 0.437], 240/20 | 2.396 [2.212, 2.518], 20/20 |
| mlx-lm-batched-no-cache | 1.417 [1.346, 1.474], 240/20 | 0.966 [0.911, 0.995], 240/20 | 1.077 [1.051, 1.110], 240/20 | 0.920 [0.888, 0.938], 20/20 |
| ullm-cache-off-twin | 1.004 [0.985, 1.020], 240/20 | 1.001 [0.984, 1.015], 240/20 | 1.005 [0.993, 1.018], 240/20 | 0.985 [0.974, 1.011], 20/20 |
| floor | ±0.020 | ±0.016 | ±0.018 | ±0.026 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| ullm-cache-off | 240 | 3468.2, 10542.8, 11600.3 [11033.8, 11958.2] | 92.0, 152.7, 204.4 [166.9, 216.7] | 18062.9, 32678.3, 36013.1 [34361.1, 43814.2] | 618 MHz 40%, 338 MHz 21%, 796 MHz 21% |
| ullm-cache-off-twin | 240 | 3380.1, 10882.2, 12651.2 [11211.0, 12762.4] | 92.4, 163.8, 194.6 [182.2, 241.7] | 18755.8, 32265.6, 35898.3 [34298.8, 41001.1] | 618 MHz 44%, 338 MHz 20%, 796 MHz 20% |
| ullm-cache-on | 240 | 234.5, 547.3, 614.1 [579.5, 1001.7] | 48.1, 54.8, 57.7 [55.5, 58.2] | 7697.7, 13785.9, 15426.0 [14093.1, 15636.3] | 618 MHz 59%, 796 MHz 21%, 338 MHz 10% |
| mlx-lm-batched-no-cache | 240 | 5102.7, 13242.1, 14139.1 [13248.9, 14141.4] | 79.5, 135.1, 169.2 [139.6, 204.9] | 20375.1, 34632.4, 41213.3 [37109.6, 47085.4] | 618 MHz 35%, 796 MHz 28%, 338 MHz 16% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm-cache-off | 8839 | 58.42% | 5.66 |
| ullm-cache-off-twin | 9648 | 58.22% | 5.41 |
| ullm-cache-on | 1018 | 10.75% | 4.49 |
| mlx-lm-batched-no-cache | 6611 | 53.32% | 9.42 |
