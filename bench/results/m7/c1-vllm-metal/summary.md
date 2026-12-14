# DISCARDED: c1-vllm-metal, concurrency 1

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `vllm-metal`, `vllm-metal-no-pipeline`, `vllm-metal-no-gqa-decode`, `vllm-metal-no-native-sampling`. One server per chunk.
- 6 prompts and 1 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `7832164194bb` (dirty tree). Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 49%, Low Power Mode False. Over 43 probes: charging in 42, lid open in 43.

## Gates

- **Conditions**: passed. 1773 clock samples, 43 probes on AC.
- **Liveness**: FAILED. 6 of 42 blocks, ended completed; 0 of 294 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 2.0/6, mlx-lm-batched-no-cache-twin 2.0/6, ullm 1.9/6, vllm-metal 3.3/7, vllm-metal-no-pipeline 3.4/7, vllm-metal-no-gqa-decode 3.4/7, vllm-metal-no-native-sampling 3.4/7; swap never grew.
- **Twin**: passed. Peak 1.0014 (limit 0.005).

## Regimes

Peak 3, Sustained 0, Transition 3 blocks. Transition blocks are in raw.jsonl and in no table.

## Peak

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.937 [0.931, 0.945], 18/3 | 1.010 [1.006, 1.012], 18/3 | 0.994 [0.991, 1.001], 18/3 | 0.986 [0.984, 1.002], 3/3 |
| vllm-metal | 0.975 [0.960, 0.978], 18/3 | 0.949 [0.946, 0.951], 18/3 | 0.954 [0.942, 0.956], 18/3 | 1.046 [1.045, 1.048], 3/3 |
| vllm-metal-no-pipeline | 0.978 [0.966, 0.984], 18/3 | 1.057 [1.051, 1.061], 18/3 | 1.040 [1.033, 1.049], 18/3 | 0.955 [0.953, 0.964], 3/3 |
| vllm-metal-no-gqa-decode | 0.975 [0.965, 0.975], 18/3 | 0.949 [0.946, 0.951], 18/3 | 0.955 [0.945, 0.956], 18/3 | 1.046 [1.045, 1.048], 3/3 |
| vllm-metal-no-native-sampling | 0.974 [0.966, 0.974], 18/3 | 0.949 [0.947, 0.955], 18/3 | 0.956 [0.943, 0.959], 18/3 | 1.045 [1.044, 1.050], 3/3 |
| mlx-lm-batched-no-cache-twin | 0.999 [0.994, 1.004], 18/3 | 1.001 [0.997, 1.002], 18/3 | 1.000 [0.997, 1.003], 18/3 | 1.000 [0.998, 1.003], 3/3 |
| floor | ±0.006 | ±0.003 | ±0.003 | ±0.003 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 18 | 491.6, 782.0, 782.0 [670.5, 782.0] | 11.8, 12.1, 12.1 [11.9, 12.1] | 2806.8, 4197.2, 4197.2 [3604.9, 4197.2] | 100% [100%, 100%] | 1470 MHz 98%, 1338 MHz 2%, 338 MHz 0% |
| mlx-lm-batched-no-cache-twin | 18 | 494.3, 781.2, 781.2 [666.5, 781.2] | 11.8, 12.1, 12.1 [11.9, 12.1] | 2807.4, 4201.8, 4201.8 [3606.5, 4201.8] | 100% [100%, 100%] | 1470 MHz 98%, 1338 MHz 2%, 338 MHz 0% |
| ullm | 18 | 467.9, 738.7, 738.7 [632.4, 738.7] | 11.8, 13.3, 13.3 [12.7, 13.3] | 2812.6, 4502.1, 4502.1 [3586.3, 4502.1] | 100% [100%, 100%] | 1470 MHz 98%, 1338 MHz 1%, 338 MHz 0% |
| vllm-metal | 18 | 480.0, 766.3, 766.3 [655.6, 766.3] | 11.2, 11.5, 11.5 [11.3, 11.5] | 2667.0, 4016.2, 4016.2 [3458.7, 4016.2] | 100% [100%, 100%] | 1470 MHz 99%, 1338 MHz 1%, 338 MHz 0% |
| vllm-metal-no-pipeline | 18 | 483.2, 770.2, 770.2 [656.8, 770.2] | 12.5, 12.8, 12.8 [12.6, 12.8] | 2928.0, 4395.7, 4395.7 [3802.5, 4395.7] | 100% [100%, 100%] | 1470 MHz 99%, 1338 MHz 1%, 338 MHz 0% |
| vllm-metal-no-gqa-decode | 18 | 479.9, 769.2, 769.2 [656.3, 769.2] | 11.2, 11.5, 11.5 [11.3, 11.5] | 2665.4, 4018.1, 4018.1 [3461.4, 4018.1] | 100% [100%, 100%] | 1470 MHz 98%, 1338 MHz 2%, 338 MHz 0% |
| vllm-metal-no-native-sampling | 18 | 479.6, 769.3, 769.3 [655.7, 769.3] | 11.2, 11.5, 11.5 [11.3, 11.5] | 2669.5, 4027.8, 4027.8 [3451.4, 4027.8] | 100% [100%, 100%] | 1470 MHz 98%, 1338 MHz 2%, 338 MHz 0% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 37 | 0.00% | 2.00 |
| mlx-lm-batched-no-cache-twin | 37 | 0.00% | 2.00 |
| ullm | 33 | 0.00% | 1.91 |
| vllm-metal | 35 | 0.00% | 3.35 |
| vllm-metal-no-pipeline | 39 | 0.00% | 3.35 |
| vllm-metal-no-gqa-decode | 35 | 0.00% | 3.37 |
| vllm-metal-no-native-sampling | 35 | 0.00% | 3.44 |

## Same completion length as `mlx-lm-batched-no-cache`, prompt by prompt

- mlx-lm-batched-no-cache-twin: 36 of 36 prompts
- ullm: 35 of 36 prompts
- vllm-metal: 34 of 36 prompts
- vllm-metal-no-pipeline: 34 of 36 prompts
- vllm-metal-no-gqa-decode: 34 of 36 prompts
- vllm-metal-no-native-sampling: 34 of 36 prompts
