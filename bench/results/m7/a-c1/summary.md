# VALID: m7-a-c1, concurrency 1

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `mlx-lm-batched`, `vllm-mlx`, `vllm-metal`, `ollama`, `mlx-lm-sequential-no-cache`. One server per chunk.
- 12 prompts and 2 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 24%, Low Power Mode False. Over 169 probes: charging in 74, lid open in 169.

## Gates

- **Conditions**: passed. 11227 clock samples, 169 probes on AC.
- **Liveness**: passed. 21 of 21 blocks, ended completed; 0 of 2352 requests failed; 0 prompt lengths differ; ollama renders its own template: 294 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 2.0/6, mlx-lm-batched-no-cache-twin 2.0/6, ullm 2.0/6, mlx-lm-batched 2.7/7, vllm-mlx 2.8/7, vllm-metal 3.4/7, ollama 4.7/11, mlx-lm-sequential-no-cache 1.9/6; swap never grew.
- **Twin**: passed. Sustained 1.0009 (limit 0.03).

## Regimes

Peak 0, Sustained 20, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.950 [0.934, 0.975], 240/20 | 1.017 [1.005, 1.040], 240/20, within noise | 0.987 [0.970, 1.018], 240/20, within noise | 1.022 [0.977, 1.040], 20/20 |
| mlx-lm-batched | 1.001 [0.989, 1.015], 240/20, within noise | 1.001 [0.991, 1.012], 240/20, within noise | 1.000 [0.986, 1.013], 240/20, within noise | 1.002 [0.979, 1.026], 20/20, within noise |
| vllm-mlx | 0.980 [0.968, 1.002], 240/20 | 0.987 [0.966, 1.010], 240/20, within noise | 0.984 [0.962, 1.003], 240/20, within noise | 1.021 [0.992, 1.048], 20/20 |
| vllm-metal | 0.961 [0.923, 0.991], 240/20 | 0.916 [0.904, 0.935], 240/20 | 0.930 [0.906, 0.955], 240/20 | 1.083 [1.041, 1.109], 20/20 |
| ollama | 0.931 [0.913, 0.955], 240/20 | 1.256 [1.230, 1.298], 240/20 | 1.135 [1.115, 1.168], 240/20 | 0.880 [0.868, 0.906], 20/20 |
| mlx-lm-sequential-no-cache | 0.972 [0.960, 0.984], 240/20 | 0.994 [0.985, 1.002], 240/20, within noise | 0.985 [0.971, 0.994], 240/20, within noise | 1.017 [0.993, 1.023], 20/20 |
| mlx-lm-batched-no-cache-twin | 1.004 [0.988, 1.015], 240/20 | 1.001 [0.996, 1.017], 240/20 | 1.003 [0.990, 1.018], 240/20 | 0.998 [0.993, 1.010], 20/20 |
| floor | ±0.015 | ±0.017 | ±0.018 | ±0.010 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 240 | 1348.1, 2111.4, 2328.0 [2165.6, 2645.2] | 14.3, 18.8, 19.4 [18.7, 19.7] | 3990.6, 6440.1, 7286.2 [6792.5, 7666.5] | 19% [15%, 24%] | 618 MHz 39%, 338 MHz 30%, 796 MHz 19% |
| mlx-lm-batched-no-cache-twin | 240 | 1359.7, 2121.1, 2359.7 [2221.1, 2679.5] | 14.5, 19.0, 20.0 [18.9, 20.5] | 3977.0, 6457.9, 7500.9 [6828.5, 7849.0] | 21% [16%, 27%] | 618 MHz 39%, 338 MHz 31%, 796 MHz 18% |
| ullm | 240 | 1348.6, 1995.8, 2205.1 [2081.5, 2328.5] | 14.9, 19.1, 19.7 [19.1, 20.2] | 3967.5, 6419.1, 7417.4 [6920.9, 7715.5] | 22% [17%, 30%] | 618 MHz 41%, 338 MHz 29%, 796 MHz 19% |
| mlx-lm-batched | 240 | 1395.5, 2093.7, 2463.3 [2152.3, 2645.8] | 14.8, 19.1, 19.8 [19.1, 20.5] | 3988.2, 6481.4, 7473.4 [6732.0, 8433.8] | 20% [16%, 25%] | 618 MHz 41%, 338 MHz 31%, 796 MHz 20% |
| vllm-mlx | 240 | 1410.4, 2070.0, 2342.1 [2141.1, 2533.2] | 14.7, 18.3, 19.1 [18.3, 20.0] | 3890.7, 6342.5, 7059.2 [6552.4, 7998.9] | 22% [16%, 28%] | 618 MHz 46%, 338 MHz 29%, 796 MHz 17% |
| vllm-metal | 240 | 1348.4, 2126.9, 2367.4 [2194.4, 2631.9] | 12.9, 17.1, 18.1 [17.1, 18.7] | 3601.7, 6062.3, 6826.3 [6362.5, 7195.4] | 24% [19%, 30%] | 618 MHz 29%, 338 MHz 25%, 928 MHz 14% |
| ollama | 240 | 1324.9, 1907.2, 2159.6 [1970.5, 2267.3] | 18.9, 21.7, 22.6 [21.7, 23.3] | 4743.7, 7000.9, 7993.9 [7320.0, 8724.7] | 22% [18%, 27%] | 618 MHz 37%, 796 MHz 28%, 928 MHz 16% |
| mlx-lm-sequential-no-cache | 240 | 1358.1, 2038.5, 2211.1 [2135.4, 2518.6] | 14.3, 18.6, 19.2 [18.4, 19.3] | 3931.7, 6278.9, 6973.8 [6719.9, 7548.7] | 20% [16%, 24%] | 618 MHz 40%, 338 MHz 30%, 796 MHz 19% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 113 | 0.02% | 2.01 |
| mlx-lm-batched-no-cache-twin | 90 | 0.00% | 2.01 |
| ullm | 87 | 0.00% | 1.97 |
| mlx-lm-batched | 101 | 0.03% | 2.70 |
| vllm-mlx | 114 | 0.03% | 2.84 |
| vllm-metal | 98 | 0.00% | 3.44 |
| ollama | 121 | 0.01% | 4.67 |
| mlx-lm-sequential-no-cache | 105 | 0.02% | 1.93 |

## Same completion length as `mlx-lm-batched-no-cache`, prompt by prompt

- mlx-lm-batched-no-cache-twin: 252 of 252 prompts
- ullm: 241 of 252 prompts
- mlx-lm-batched: 245 of 252 prompts
- vllm-mlx: 241 of 252 prompts
- vllm-metal: 238 of 252 prompts
- ollama: 235 of 252 prompts
- mlx-lm-sequential-no-cache: 241 of 252 prompts
