# VALID: m7-a-r4, open loop at 0.568 requests/s

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 61.

## Gates

- **Conditions**: passed. 5061 clock samples, 61 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 1920 requests failed; 0 prompt lengths differ; ollama renders its own template: 320 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 7.4/14, mlx-lm-batched-no-cache-twin 7.4/14, ullm 4.1/9, vllm-mlx 7.8/15, vllm-metal 3.4/7, ollama 5.9/11; swap never grew.
- **Twin**: passed. Sustained 0.9860 (limit 0.03).

## Regimes

Peak 0, Sustained 9, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.227 [0.143, 0.341], 216/9 | 0.782 [0.544, 0.863], 216/9 | 0.546 [0.468, 0.649], 216/9 | 1.140 [1.069, 1.237], 9/9 |
| vllm-mlx | 0.516 [0.379, 0.644], 216/9 | 0.827 [0.711, 0.940], 216/9 | 0.686 [0.632, 0.746], 216/9 | 1.089 [1.034, 1.157], 9/9 |
| vllm-metal | 0.317 [0.220, 0.453], 216/9 | 0.577 [0.438, 0.753], 216/9 | 0.470 [0.391, 0.567], 216/9 | 1.146 [1.080, 1.350], 9/9 |
| ollama | 0.323 [0.209, 0.440], 216/9 | 1.366 [1.184, 1.672], 216/9 | 1.036 [0.812, 1.331], 216/9, within noise | 0.912 [0.837, 1.072], 9/9 |
| mlx-lm-batched-no-cache-twin | 1.004 [0.980, 1.069], 216/9 | 0.986 [0.969, 1.004], 216/9 | 0.989 [0.967, 1.041], 216/9 | 1.002 [0.963, 1.016], 9/9 |
| floor | ±0.069 | ±0.031 | ±0.041 | ±0.037 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 216 | 4133.5, 16931.6, 19719.6 [11496.2, 20730.4] | 76.9, 180.4, 298.9 [175.0, 390.8] | 18825.2, 40487.8, 44332.9 [35975.2, 45479.8] | 7% [3%, 12%] | 1056 MHz 35%, 1170 MHz 26%, 928 MHz 17% |
| mlx-lm-batched-no-cache-twin | 216 | 4397.8, 16823.5, 19414.2 [13520.3, 20482.0] | 73.6, 174.4, 277.8 [172.4, 336.5] | 19442.9, 41144.6, 43075.8 [38467.5, 47793.2] | 9% [4%, 14%] | 1056 MHz 35%, 1170 MHz 26%, 928 MHz 15% |
| ullm | 216 | 789.4, 1931.7, 2425.8 [2016.3, 2560.7] | 51.7, 118.0, 150.9 [102.8, 181.7] | 9325.4, 24136.0, 27904.3 [20258.3, 28635.5] | 34% [25%, 44%] | 1170 MHz 25%, 1056 MHz 23%, 928 MHz 15% |
| vllm-mlx | 216 | 1651.7, 5004.7, 7188.2 [4922.1, 7471.2] | 54.4, 131.1, 188.7 [126.4, 238.8] | 11994.4, 26890.0, 32133.8 [24336.5, 33950.5] | 14% [9%, 18%] | 928 MHz 31%, 1056 MHz 31%, 1170 MHz 14% |
| vllm-metal | 216 | 1076.6, 2973.2, 3728.3 [2939.8, 3958.0] | 38.5, 93.4, 149.2 [76.3, 186.9] | 7548.6, 20471.6, 26886.5 [14962.6, 27812.5] | 35% [25%, 44%] | 1056 MHz 42%, 928 MHz 27%, 1170 MHz 13% |
| ollama | 216 | 1074.6, 2719.8, 3987.1 [2956.1, 4418.4] | 113.1, 169.8, 195.6 [171.5, 213.0] | 18742.1, 34461.3, 36583.0 [35539.0, 39104.4] | 7% [3%, 12%] | 928 MHz 43%, 1056 MHz 26%, 796 MHz 16% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 7901 | 45.12% | 7.36 |
| mlx-lm-batched-no-cache-twin | 6565 | 43.45% | 7.36 |
| ullm | 4443 | 36.01% | 4.14 |
| vllm-mlx | 3248 | 48.83% | 7.75 |
| vllm-metal | 2152 | 32.65% | 3.38 |
| ollama | 2289 | 53.75% | 5.88 |
