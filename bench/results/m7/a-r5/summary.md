# VALID: m7-a-r5, open loop at 0.709 requests/s

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 61.

## Gates

- **Conditions**: passed. 4781 clock samples, 61 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 1920 requests failed; 0 prompt lengths differ; ollama renders its own template: 320 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 7.4/14, mlx-lm-batched-no-cache-twin 7.4/14, ullm 4.6/9, vllm-mlx 8.3/15, vllm-metal 3.4/7, ollama 5.8/11; swap never grew.
- **Twin**: passed. Sustained 1.0095 (limit 0.03).

## Regimes

Peak 0, Sustained 9, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.119 [0.095, 0.171], 216/9 | 0.850 [0.758, 1.001], 216/9 | 0.556 [0.502, 0.595], 216/9 | 1.259 [1.181, 1.405], 9/9 |
| vllm-mlx | 0.350 [0.300, 0.464], 216/9 | 0.856 [0.774, 0.970], 216/9 | 0.655 [0.631, 0.697], 216/9 | 1.179 [1.137, 1.257], 9/9 |
| vllm-metal | 0.196 [0.158, 0.261], 216/9 | 0.709 [0.559, 0.852], 216/9 | 0.471 [0.385, 0.533], 216/9 | 1.305 [1.266, 1.483], 9/9 |
| ollama | 0.176 [0.143, 0.250], 216/9 | 1.114 [1.009, 1.258], 216/9 | 0.736 [0.659, 0.830], 216/9 | 1.075 [1.021, 1.139], 9/9 |
| mlx-lm-batched-no-cache-twin | 1.035 [1.007, 1.045], 216/9 | 1.010 [0.984, 1.019], 216/9 | 1.023 [0.989, 1.031], 216/9 | 0.981 [0.964, 1.013], 9/9 |
| floor | ±0.045 | ±0.019 | ±0.031 | ±0.036 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 216 | 9029.9, 19824.2, 21622.7 [17348.1, 22900.0] | 97.1, 228.6, 333.2 [266.6, 402.5] | 27222.4, 45299.9, 46819.9 [45299.9, 49302.1] | 4% [2%, 6%] | 1056 MHz 43%, 1170 MHz 27%, 928 MHz 14% |
| mlx-lm-batched-no-cache-twin | 216 | 9725.2, 20463.4, 22826.7 [18155.0, 24661.7] | 94.0, 221.8, 325.3 [254.8, 413.7] | 27228.9, 45236.1, 48215.6 [45024.6, 50282.3] | 4% [2%, 6%] | 1056 MHz 43%, 1170 MHz 27%, 928 MHz 15% |
| ullm | 216 | 881.3, 2283.1, 2988.4 [2140.6, 4121.4] | 83.8, 152.7, 169.4 [152.7, 200.2] | 13585.0, 26858.5, 29460.5 [26333.7, 31592.3] | 15% [9%, 21%] | 1170 MHz 32%, 1056 MHz 28%, 928 MHz 13% |
| vllm-mlx | 216 | 2275.3, 8094.1, 10755.7 [6100.1, 11266.4] | 83.9, 155.8, 215.8 [159.0, 232.4] | 16902.4, 29971.9, 34276.8 [29079.0, 37022.1] | 6% [2%, 10%] | 928 MHz 34%, 1056 MHz 34%, 1170 MHz 14% |
| vllm-metal | 216 | 1239.7, 3643.7, 5246.3 [3242.6, 5482.5] | 60.9, 121.1, 160.5 [121.1, 199.9] | 11565.8, 25576.9, 28791.0 [21220.5, 30667.0] | 17% [10%, 23%] | 1056 MHz 51%, 928 MHz 22%, 1170 MHz 17% |
| ollama | 216 | 1183.7, 3478.4, 6744.6 [3728.2, 7501.9] | 107.6, 165.9, 185.1 [176.3, 190.8] | 19532.2, 32119.1, 35470.9 [33015.0, 36615.9] | 4% [1%, 9%] | 928 MHz 44%, 1056 MHz 33%, 796 MHz 12% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 8504 | 48.93% | 7.37 |
| mlx-lm-batched-no-cache-twin | 8678 | 48.05% | 7.37 |
| ullm | 6807 | 41.05% | 4.58 |
| vllm-mlx | 4245 | 54.70% | 8.34 |
| vllm-metal | 2819 | 36.21% | 3.36 |
| ollama | 1990 | 47.74% | 5.76 |
