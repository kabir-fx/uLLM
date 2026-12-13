# VALID: m7-a-r3, open loop at 0.426 requests/s

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 61.

## Gates

- **Conditions**: passed. 5681 clock samples, 61 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 1920 requests failed; 0 prompt lengths differ; ollama renders its own template: 320 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 7.4/14, mlx-lm-batched-no-cache-twin 7.4/14, ullm 3.7/9, vllm-mlx 7.7/15, vllm-metal 3.5/7, ollama 6.0/11; swap never grew.
- **Twin**: passed. Peak 1.0030 (limit 0.005); Sustained 0.9959 (limit 0.03).

## Regimes

Peak 1, Sustained 8, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Peak

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.812 no interval, 24/1, within noise | 1.004 no interval, 24/1, within noise | 0.943 no interval, 24/1, within noise | 1.012 no interval, 1/1, within noise |
| vllm-mlx | 0.948 no interval, 24/1, within noise | 0.860 no interval, 24/1, within noise | 0.866 no interval, 24/1, within noise | 1.014 no interval, 1/1, within noise |
| vllm-metal | 0.826 no interval, 24/1, within noise | 0.875 no interval, 24/1, within noise | 0.855 no interval, 24/1, within noise | 1.022 no interval, 1/1, within noise |
| ollama | 0.872 no interval, 24/1, within noise | 1.449 no interval, 24/1, within noise | 1.244 no interval, 24/1, within noise | 0.994 no interval, 1/1, within noise |
| mlx-lm-batched-no-cache-twin | 1.026 no interval, 24/1 | 1.003 no interval, 24/1 | 1.011 no interval, 24/1 | 0.998 no interval, 1/1 |
| floor | n/a | n/a | n/a | n/a |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 24 | 626.7, 1303.6, 1983.0 | 15.2, 22.9, 28.1 | 3261.0, 5947.1, 7469.0 | 79% | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 1% |
| mlx-lm-batched-no-cache-twin | 24 | 632.3, 1362.1, 2041.0 | 15.8, 22.9, 29.2 | 3189.1, 6123.6, 7536.7 | 83% | 1470 MHz 97%, 338 MHz 1%, 1338 MHz 1% |
| ullm | 24 | 535.4, 727.9, 736.0 | 15.5, 22.1, 25.5 | 2999.9, 5653.8, 6485.9 | 100% | 1470 MHz 97%, 338 MHz 1%, 1338 MHz 1% |
| vllm-mlx | 24 | 586.9, 763.8, 777.6 | 13.4, 19.5, 20.7 | 2742.8, 5138.6, 5767.2 | 100% | 1470 MHz 97%, 338 MHz 1%, 1338 MHz 1% |
| vllm-metal | 24 | 578.4, 753.7, 840.5 | 13.3, 19.5, 20.6 | 2833.7, 5150.4, 5675.9 | 100% | 1470 MHz 98%, 1338 MHz 1%, 338 MHz 1% |
| ollama | 24 | 562.5, 751.6, 827.7 | 26.3, 61.4, 65.2 | 5433.8, 13285.0, 13543.6 | 62% | 1470 MHz 98%, 1338 MHz 1%, 338 MHz 1% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 827 | 14.83% | 7.36 |
| mlx-lm-batched-no-cache-twin | 830 | 14.78% | 7.36 |
| ullm | 646 | 15.20% | 3.73 |
| vllm-mlx | 635 | 16.30% | 7.72 |
| vllm-metal | 646 | 16.26% | 3.48 |
| ollama | 774 | 16.43% | 5.95 |

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.408 [0.249, 0.541], 192/8 | 0.920 [0.778, 0.980], 192/8 | 0.696 [0.494, 0.810], 192/8 | 1.035 [1.012, 1.104], 8/8 |
| vllm-mlx | 0.653 [0.471, 0.745], 192/8 | 0.904 [0.784, 0.989], 192/8 | 0.809 [0.629, 0.904], 192/8 | 1.037 [0.997, 1.063], 8/8 |
| vllm-metal | 0.505 [0.323, 0.637], 192/8 | 0.745 [0.616, 0.839], 192/8 | 0.611 [0.471, 0.708], 192/8 | 1.025 [1.012, 1.103], 8/8 |
| ollama | 0.583 [0.360, 0.768], 192/8 | 1.981 [1.430, 2.464], 192/8 | 1.437 [1.020, 1.887], 192/8 | 0.918 [0.870, 0.945], 8/8 |
| mlx-lm-batched-no-cache-twin | 0.985 [0.964, 1.014], 192/8 | 0.996 [0.987, 1.029], 192/8 | 0.983 [0.977, 1.012], 192/8 | 1.005 [0.999, 1.015], 8/8 |
| floor | ±0.036 | ±0.029 | ±0.023 | ±0.015 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 192 | 2212.7, 16443.8, 21506.5 [7609.6, 21676.4] | 37.2, 152.0, 320.5 [108.0, 348.5] | 9543.4, 39155.5, 45717.3 [20168.7, 46131.3] | 24% [14%, 33%] | 1170 MHz 19%, 1056 MHz 19%, 1470 MHz 15% |
| mlx-lm-batched-no-cache-twin | 192 | 2048.2, 15845.9, 20364.1 [7702.5, 20534.0] | 37.8, 158.0, 254.3 [134.7, 339.9] | 9502.1, 38492.7, 44810.7 [21587.1, 45210.0] | 24% [14%, 35%] | 1170 MHz 20%, 1056 MHz 19%, 928 MHz 15% |
| ullm | 192 | 764.2, 1913.9, 2150.6 [2114.8, 2380.9] | 30.2, 89.6, 129.5 [73.5, 138.7] | 5988.4, 17142.0, 24157.1 [13995.2, 24707.0] | 55% [43%, 67%] | 1470 MHz 22%, 1170 MHz 17%, 1056 MHz 16% |
| vllm-mlx | 192 | 1223.0, 4810.6, 5924.5 [4784.6, 6431.9] | 35.8, 99.9, 163.5 [88.5, 228.2] | 7977.3, 20202.1, 26811.4 [15940.4, 27527.8] | 35% [23%, 47%] | 1056 MHz 24%, 928 MHz 20%, 1170 MHz 16% |
| vllm-metal | 192 | 982.8, 3204.4, 3889.0 [3239.5, 4491.0] | 23.6, 77.2, 131.1 [57.7, 136.8] | 5042.4, 15966.6, 23836.9 [11091.1, 24353.7] | 50% [39%, 60%] | 1056 MHz 24%, 928 MHz 21%, 1470 MHz 17% |
| ollama | 192 | 1106.5, 2858.6, 3817.1 [3496.4, 4492.0] | 87.3, 168.2, 202.9 [175.6, 220.5] | 15303.2, 32836.7, 39238.0 [29271.3, 40253.7] | 9% [4%, 16%] | 928 MHz 28%, 1056 MHz 21%, 796 MHz 20% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 5760 | 37.87% | 7.36 |
| mlx-lm-batched-no-cache-twin | 5735 | 39.71% | 7.36 |
| ullm | 4737 | 30.88% | 3.73 |
| vllm-mlx | 3429 | 35.97% | 7.72 |
| vllm-metal | 2241 | 27.41% | 3.48 |
| ollama | 2220 | 46.15% | 5.95 |
