# VALID: m7-a-c8, concurrency 8

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `mlx-lm-batched`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 32%, Low Power Mode False. Over 71 probes: charging in 49, lid open in 71.

## Gates

- **Conditions**: passed. 6638 clock samples, 71 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 2240 requests failed; 0 prompt lengths differ; ollama renders its own template: 320 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 6.5/8, mlx-lm-batched-no-cache-twin 6.5/8, ullm 3.3/5, mlx-lm-batched 9.1/12, vllm-mlx 7.6/10, vllm-metal 3.5/5, ollama 5.6/11; swap never grew.
- **Twin**: passed. Sustained 0.9907 (limit 0.03).

## Regimes

Peak 0, Sustained 9, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.556 [0.520, 0.585], 216/9 | 0.988 [0.959, 1.023], 216/9, within noise | 0.906 [0.875, 0.917], 216/9 | 1.093 [1.084, 1.132], 9/9, within noise |
| mlx-lm-batched | 0.999 [0.931, 1.042], 216/9, within noise | 0.983 [0.950, 1.039], 216/9, within noise | 0.994 [0.945, 1.048], 216/9, within noise | 1.016 [0.952, 1.075], 9/9, within noise |
| vllm-mlx | 1.007 [0.985, 1.039], 216/9, within noise | 0.947 [0.915, 0.992], 216/9, within noise | 0.972 [0.934, 0.994], 216/9, within noise | 1.009 [0.990, 1.111], 9/9, within noise |
| vllm-metal | 0.750 [0.709, 0.789], 216/9 | 1.012 [0.969, 1.051], 216/9, within noise | 0.929 [0.913, 0.986], 216/9, within noise | 1.074 [0.971, 1.110], 9/9, within noise |
| ollama | 0.795 [0.756, 0.821], 216/9 | 1.695 [1.617, 1.757], 216/9 | 1.457 [1.425, 1.577], 216/9 | 0.706 [0.650, 0.738], 9/9 |
| mlx-lm-batched-no-cache-twin | 0.998 [0.913, 1.061], 216/9 | 0.991 [0.946, 1.063], 216/9 | 0.992 [0.924, 1.065], 216/9 | 1.005 [0.916, 1.123], 9/9 |
| floor | ±0.087 | ±0.063 | ±0.076 | ±0.123 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 216 | 2587.8, 10012.0, 11125.6 [9690.8, 11128.6] | 82.4, 112.6, 122.5 [115.3, 128.4] | 17288.7, 31421.0, 37557.5 [33687.0, 39258.8] | 0% [0%, 0%] | 796 MHz 44%, 618 MHz 31%, 928 MHz 16% |
| mlx-lm-batched-no-cache-twin | 216 | 2118.7, 10940.2, 11749.4 [9653.7, 11749.9] | 79.4, 120.9, 141.1 [114.5, 143.2] | 17246.4, 32317.2, 40122.0 [32603.0, 41886.4] | 1% [0%, 3%] | 796 MHz 41%, 618 MHz 32%, 928 MHz 14% |
| ullm | 216 | 1129.4, 6391.2, 7508.6 [6795.4, 9049.3] | 84.7, 118.6, 137.1 [113.6, 160.1] | 15012.5, 28604.5, 34419.7 [31230.4, 37673.4] | 6% [3%, 8%] | 796 MHz 31%, 928 MHz 30%, 618 MHz 18% |
| mlx-lm-batched | 216 | 2343.4, 10902.8, 11596.6 [9581.3, 11600.3] | 80.1, 119.9, 128.0 [107.2, 143.2] | 16969.8, 31722.2, 40507.4 [31727.5, 42313.7] | 0% [0%, 0%] | 796 MHz 44%, 618 MHz 24%, 928 MHz 20% |
| vllm-mlx | 216 | 1702.4, 10583.1, 12658.5 [10525.8, 12658.6] | 75.3, 113.8, 133.5 [113.8, 146.0] | 16857.0, 29609.2, 36529.0 [31895.3, 39678.2] | 2% [0%, 4%] | 618 MHz 51%, 796 MHz 31%, 928 MHz 9% |
| vllm-metal | 216 | 1544.6, 7483.1, 8257.6 [7312.5, 8257.8] | 83.0, 110.3, 131.9 [108.9, 137.5] | 16045.3, 28823.4, 33307.6 [31108.6, 37721.7] | 4% [2%, 6%] | 796 MHz 45%, 618 MHz 43%, 928 MHz 6% |
| ollama | 216 | 1759.3, 7641.7, 8643.3 [7795.6, 9499.2] | 140.1, 183.2, 210.1 [179.6, 224.5] | 25890.2, 46153.7, 51299.9 [47378.3, 55634.8] | 0% [0%, 1%] | 618 MHz 42%, 796 MHz 35%, 928 MHz 10% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 3016 | 33.81% | 6.54 |
| mlx-lm-batched-no-cache-twin | 3986 | 33.79% | 6.53 |
| ullm | 6853 | 37.63% | 3.33 |
| mlx-lm-batched | 3720 | 33.85% | 9.13 |
| vllm-mlx | 3022 | 46.02% | 7.61 |
| vllm-metal | 2344 | 35.83% | 3.48 |
| ollama | 2719 | 75.58% | 5.59 |
