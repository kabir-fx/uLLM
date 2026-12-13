# VALID: m7-a-r2, open loop at 0.284 requests/s

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 0.

## Gates

- **Conditions**: passed. 7129 clock samples, 61 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 1920 requests failed; 0 prompt lengths differ; ollama renders its own template: 320 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 7.3/14, mlx-lm-batched-no-cache-twin 7.3/14, ullm 3.3/9, vllm-mlx 7.6/15, vllm-metal 3.4/7, ollama 6.0/11; swap never grew.
- **Twin**: passed. Peak 1.0026 (limit 0.005); Sustained 0.9988 (limit 0.03).

## Regimes

Peak 1, Sustained 3, Transition 6 blocks. Transition blocks are in raw.jsonl and in no table.

## Peak

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.856 no interval, 24/1, within noise | 1.035 no interval, 24/1, within noise | 0.985 no interval, 24/1, within noise | 1.010 no interval, 1/1, within noise |
| vllm-mlx | 0.916 no interval, 24/1, within noise | 0.888 no interval, 24/1, within noise | 0.886 no interval, 24/1, within noise | 1.012 no interval, 1/1, within noise |
| vllm-metal | 0.925 no interval, 24/1, within noise | 0.899 no interval, 24/1, within noise | 0.899 no interval, 24/1, within noise | 1.021 no interval, 1/1, within noise |
| ollama | 0.852 no interval, 24/1, within noise | 1.568 no interval, 24/1, within noise | 1.354 no interval, 24/1, within noise | 0.995 no interval, 1/1, within noise |
| mlx-lm-batched-no-cache-twin | 0.995 no interval, 24/1 | 1.003 no interval, 24/1 | 1.006 no interval, 24/1 | 1.000 no interval, 1/1 |
| floor | n/a | n/a | n/a | n/a |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 24 | 668.7, 997.8, 1029.0 | 13.2, 19.1, 19.3 | 2940.7, 4808.3, 5472.2 | 96% | 1470 MHz 97%, 338 MHz 1%, 1338 MHz 1% |
| mlx-lm-batched-no-cache-twin | 24 | 613.1, 938.7, 1030.2 | 13.7, 19.4, 19.6 | 2879.1, 4908.2, 6145.2 | 96% | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 0% |
| ullm | 24 | 531.8, 738.3, 756.2 | 14.0, 20.0, 21.8 | 2889.6, 4989.1, 5377.4 | 100% | 1470 MHz 97%, 338 MHz 1%, 1338 MHz 1% |
| vllm-mlx | 24 | 573.6, 799.8, 816.8 | 11.4, 16.9, 17.2 | 2611.3, 4498.1, 4787.1 | 100% | 1470 MHz 97%, 338 MHz 1%, 1338 MHz 1% |
| vllm-metal | 24 | 568.2, 809.2, 829.6 | 11.6, 17.3, 19.5 | 2730.6, 4624.5, 4763.4 | 100% | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 1% |
| ollama | 24 | 514.9, 741.1, 786.9 | 24.3, 34.2, 42.3 | 3948.0, 7890.9, 7997.5 | 100% | 1470 MHz 98%, 1338 MHz 1%, 338 MHz 1% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 624 | 11.25% | 7.34 |
| mlx-lm-batched-no-cache-twin | 625 | 12.07% | 7.35 |
| ullm | 644 | 12.01% | 3.31 |
| vllm-mlx | 632 | 12.16% | 7.61 |
| vllm-metal | 643 | 13.36% | 3.38 |
| ollama | 661 | 10.52% | 6.02 |

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.571 [0.449, 0.881], 72/3 | 1.011 [0.789, 1.045], 72/3, within noise | 0.877 [0.628, 0.994], 72/3 | 1.000 [0.998, 1.014], 3/3, within noise |
| vllm-mlx | 0.732 [0.640, 0.931], 72/3 | 0.925 [0.764, 1.354], 72/3 | 0.890 [0.731, 0.951], 72/3 | 1.003 [1.002, 1.011], 3/3, within noise |
| vllm-metal | 0.630 [0.552, 0.761], 72/3 | 0.865 [0.765, 0.873], 72/3 | 0.770 [0.602, 0.862], 72/3 | 1.003 [1.002, 1.012], 3/3, within noise |
| ollama | 0.742 [0.518, 1.112], 72/3 | 2.369 [1.583, 3.685], 72/3 | 1.895 [1.230, 2.152], 72/3 | 0.955 [0.955, 1.002], 3/3 |
| mlx-lm-batched-no-cache-twin | 0.998 [0.987, 1.023], 72/3 | 0.999 [0.987, 1.012], 72/3 | 1.003 [0.986, 1.014], 72/3 | 0.999 [0.996, 1.000], 3/3 |
| floor | ±0.023 | ±0.013 | ±0.014 | ±0.004 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 72 | 1113.9, 7052.7, 9084.3 [3027.6, 9084.3] | 17.6, 102.3, 128.9 [30.0, 128.9] | 4277.0, 24273.6, 25561.7 [10601.2, 25561.7] | 43% [21%, 62%] | 1470 MHz 27%, 1056 MHz 20%, 928 MHz 15% |
| mlx-lm-batched-no-cache-twin | 72 | 1135.8, 7067.3, 9008.4 [3290.7, 9008.4] | 18.8, 100.0, 128.4 [30.4, 128.4] | 4423.0, 23928.6, 25213.4 [10682.1, 25213.4] | 42% [25%, 58%] | 1470 MHz 27%, 1056 MHz 20%, 928 MHz 14% |
| ullm | 72 | 678.0, 1521.2, 2089.8 [1202.9, 2089.8] | 17.8, 59.5, 70.6 [37.0, 70.6] | 3957.5, 14823.5, 15826.8 [7077.6, 15826.8] | 74% [54%, 88%] | 1470 MHz 37%, 1056 MHz 13%, 1170 MHz 13% |
| vllm-mlx | 72 | 837.7, 3861.0, 4891.2 [2425.0, 4891.2] | 20.5, 68.6, 100.4 [41.1, 100.4] | 4358.5, 17332.8, 17887.4 [14036.1, 17887.4] | 61% [38%, 79%] | 1470 MHz 24%, 1056 MHz 22%, 928 MHz 17% |
| vllm-metal | 72 | 769.6, 1969.8, 2137.9 [1351.9, 2137.9] | 15.9, 54.5, 68.9 [24.6, 68.9] | 3607.8, 14494.3, 15178.1 [6342.7, 15178.1] | 69% [50%, 83%] | 1470 MHz 33%, 928 MHz 20%, 1056 MHz 18% |
| ollama | 72 | 955.1, 2045.9, 2158.3 [2003.1, 2158.3] | 51.9, 124.3, 153.5 [66.5, 153.5] | 9957.2, 26709.7, 28925.6 [18824.8, 28925.6] | 35% [29%, 42%] | 928 MHz 37%, 796 MHz 23%, 1056 MHz 20% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 3278 | 24.30% | 7.34 |
| mlx-lm-batched-no-cache-twin | 3080 | 24.79% | 7.35 |
| ullm | 2598 | 24.20% | 3.31 |
| vllm-mlx | 1848 | 24.03% | 7.61 |
| vllm-metal | 1300 | 20.07% | 3.38 |
| ollama | 1576 | 26.35% | 6.02 |
