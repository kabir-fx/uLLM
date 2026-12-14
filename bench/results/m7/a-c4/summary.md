# VALID: m7-a-c4, concurrency 4

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `mlx-lm-batched`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 12 prompts and 4 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 148 probes: charging in 0, lid open in 148.

## Gates

- **Conditions**: passed. 7405 clock samples, 148 probes on AC.
- **Liveness**: passed. 21 of 21 blocks, ended completed; 0 of 2352 requests failed; 0 prompt lengths differ; ollama renders its own template: 336 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 4.1/8, mlx-lm-batched-no-cache-twin 4.1/8, ullm 2.5/5, mlx-lm-batched 5.4/12, vllm-mlx 4.5/10, vllm-metal 3.5/5, ollama 4.7/11; swap never grew.
- **Twin**: passed. Sustained 0.9878 (limit 0.03).

## Regimes

Peak 0, Sustained 20, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.617 [0.571, 0.657], 240/20 | 1.079 [1.039, 1.107], 240/20 | 0.943 [0.930, 0.954], 240/20 | 1.056 [1.044, 1.071], 20/20 |
| mlx-lm-batched | 1.004 [0.986, 1.011], 240/20, within noise | 0.993 [0.960, 1.017], 240/20, within noise | 0.999 [0.972, 1.018], 240/20, within noise | 0.995 [0.969, 1.025], 20/20, within noise |
| vllm-mlx | 0.784 [0.751, 0.861], 240/20 | 0.943 [0.919, 0.965], 240/20 | 0.917 [0.883, 0.938], 240/20 | 1.099 [1.078, 1.115], 20/20 |
| vllm-metal | 0.747 [0.690, 0.775], 240/20 | 1.009 [0.984, 1.043], 240/20, within noise | 0.919 [0.877, 0.946], 240/20 | 1.063 [1.042, 1.114], 20/20 |
| ollama | 0.749 [0.700, 0.794], 240/20 | 1.571 [1.500, 1.601], 240/20 | 1.298 [1.234, 1.335], 240/20 | 0.767 [0.741, 0.810], 20/20 |
| mlx-lm-batched-no-cache-twin | 0.989 [0.963, 1.011], 240/20 | 0.988 [0.972, 1.008], 240/20 | 0.996 [0.980, 1.009], 240/20 | 1.007 [0.991, 1.033], 20/20 |
| floor | ±0.037 | ±0.028 | ±0.020 | ±0.033 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 240 | 2269.5, 5500.4, 5997.2 [5499.8, 5997.8] | 36.7, 49.5, 58.3 [52.8, 74.4] | 8850.4, 15914.3, 17302.5 [16066.9, 17980.6] | 8% [5%, 10%] | 796 MHz 38%, 618 MHz 37%, 928 MHz 13% |
| mlx-lm-batched-no-cache-twin | 240 | 2434.3, 5379.1, 5679.6 [5378.5, 5680.2] | 37.4, 50.9, 60.9 [54.0, 86.3] | 8602.4, 15192.1, 16975.0 [16169.4, 17092.2] | 8% [5%, 12%] | 796 MHz 37%, 618 MHz 34%, 928 MHz 15% |
| ullm | 240 | 1095.6, 3796.0, 4534.5 [4186.2, 4819.2] | 42.0, 59.5, 66.2 [63.7, 82.2] | 8454.5, 14973.2, 16431.7 [15492.6, 18254.4] | 35% [32%, 39%] | 618 MHz 35%, 796 MHz 35%, 928 MHz 13% |
| mlx-lm-batched | 240 | 2580.0, 5481.2, 5914.7 [5480.6, 5915.3] | 37.2, 49.7, 54.0 [52.9, 94.3] | 8835.2, 15458.2, 16606.9 [15959.1, 18197.0] | 5% [2%, 8%] | 796 MHz 39%, 618 MHz 35%, 928 MHz 15% |
| vllm-mlx | 240 | 1263.0, 5295.8, 5502.5 [5295.3, 5502.8] | 36.0, 50.4, 63.3 [52.6, 81.7] | 8057.4, 14624.3, 15950.1 [15327.9, 16895.2] | 30% [25%, 36%] | 796 MHz 51%, 618 MHz 26%, 928 MHz 14% |
| vllm-metal | 240 | 1308.0, 4207.8, 4593.1 [4207.6, 4593.4] | 37.0, 50.9, 57.0 [52.0, 79.9] | 8075.0, 14728.1, 16028.0 [14855.7, 16362.6] | 30% [22%, 38%] | 618 MHz 36%, 796 MHz 32%, 928 MHz 15% |
| ollama | 240 | 1395.0, 4423.3, 4677.1 [4468.9, 4966.3] | 58.1, 78.4, 81.7 [79.6, 84.4] | 11281.2, 21035.0, 22879.8 [21412.9, 23940.1] | 5% [2%, 8%] | 796 MHz 39%, 618 MHz 29%, 928 MHz 20% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 3690 | 25.92% | 4.07 |
| mlx-lm-batched-no-cache-twin | 3573 | 26.51% | 4.06 |
| ullm | 3461 | 32.78% | 2.49 |
| mlx-lm-batched | 3791 | 26.31% | 5.38 |
| vllm-mlx | 2451 | 27.15% | 4.50 |
| vllm-metal | 2118 | 28.46% | 3.45 |
| ollama | 2543 | 24.05% | 4.68 |
