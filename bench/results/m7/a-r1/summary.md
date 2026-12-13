# VALID: m7-a-r1, open loop at 0.142 requests/s

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 78%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 31.

## Gates

- **Conditions**: passed. 11988 clock samples, 61 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 1920 requests failed; 0 prompt lengths differ; ollama renders its own template: 320 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 6.5/14, mlx-lm-batched-no-cache-twin 6.5/14, ullm 3.3/9, vllm-mlx 5.9/15, vllm-metal 3.4/7, ollama 6.0/11; swap never grew.
- **Twin**: passed. Peak 0.9997 (limit 0.005).

## Regimes

Peak 3, Sustained 0, Transition 7 blocks. Transition blocks are in raw.jsonl and in no table.

## Peak

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.887 [0.842, 0.931], 72/3 | 1.022 [1.011, 1.026], 72/3 | 0.983 [0.976, 0.989], 72/3 | 1.000 [0.999, 1.007], 3/3, within noise |
| vllm-mlx | 1.000 [0.978, 1.002], 72/3, within noise | 0.913 [0.874, 0.925], 72/3 | 0.930 [0.890, 0.946], 72/3 | 1.004 [1.001, 1.008], 3/3 |
| vllm-metal | 1.015 [0.971, 1.041], 72/3 | 0.901 [0.877, 0.935], 72/3 | 0.912 [0.907, 0.926], 72/3 | 1.000 [0.984, 1.004], 3/3, within noise |
| ollama | 0.896 [0.864, 0.930], 72/3 | 1.209 [1.167, 1.264], 72/3 | 1.118 [1.087, 1.169], 72/3 | 0.999 [0.978, 1.012], 3/3 |
| mlx-lm-batched-no-cache-twin | 0.996 [0.988, 1.003], 72/3 | 1.000 [0.998, 1.002], 72/3 | 0.998 [0.995, 1.005], 72/3 | 1.000 [1.000, 1.000], 3/3 |
| floor | ±0.012 | ±0.002 | ±0.005 | ±0.000 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 72 | 602.4, 1786.5, 1876.9 [1541.4, 1876.9] | 12.7, 18.2, 26.4 [17.1, 26.4] | 3200.8, 4742.1, 6366.8 [4742.1, 6366.8] | 85% [83%, 88%] | 1470 MHz 96%, 338 MHz 1%, 1338 MHz 1% |
| mlx-lm-batched-no-cache-twin | 72 | 606.7, 1780.2, 1944.8 [1532.0, 1944.8] | 12.7, 17.9, 26.5 [17.1, 26.5] | 3244.9, 4975.6, 6334.8 [4709.6, 6334.8] | 85% [83%, 88%] | 1470 MHz 96%, 338 MHz 1%, 1338 MHz 1% |
| ullm | 72 | 525.1, 964.9, 1145.5 [964.9, 1145.5] | 12.8, 19.3, 26.5 [19.3, 26.5] | 2904.1, 4720.7, 5305.2 [4328.7, 5305.2] | 96% [92%, 100%] | 1470 MHz 97%, 338 MHz 1%, 1338 MHz 1% |
| vllm-mlx | 72 | 581.2, 1415.6, 1464.9 [1128.0, 1464.9] | 11.0, 23.2, 37.1 [17.2, 37.1] | 2958.5, 6649.9, 7749.8 [3966.5, 7749.8] | 86% [83%, 92%] | 1470 MHz 96%, 1338 MHz 2%, 338 MHz 1% |
| vllm-metal | 72 | 604.2, 1285.1, 1345.0 [1054.9, 1345.0] | 11.3, 17.3, 21.7 [17.4, 21.7] | 2661.1, 4205.2, 4926.4 [4061.1, 4926.4] | 88% [83%, 92%] | 1470 MHz 97%, 338 MHz 1%, 928 MHz 1% |
| ollama | 72 | 536.1, 1010.6, 1199.9 [1009.2, 1199.9] | 15.3, 28.8, 54.2 [21.9, 54.2] | 3534.2, 6454.1, 7620.1 [5156.4, 7620.1] | 92% [92%, 92%] | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 0% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 1043 | 5.32% | 6.53 |
| mlx-lm-batched-no-cache-twin | 1041 | 5.32% | 6.52 |
| ullm | 1075 | 7.09% | 3.32 |
| vllm-mlx | 1047 | 5.83% | 5.89 |
| vllm-metal | 1033 | 5.89% | 3.45 |
| ollama | 1090 | 6.79% | 6.02 |
