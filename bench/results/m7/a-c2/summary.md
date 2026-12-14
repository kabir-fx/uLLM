# VALID: m7-a-c2, concurrency 2

- Baseline `mlx-lm-batched-no-cache` and its twin; engines `ullm`, `mlx-lm-batched`, `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 12 prompts and 2 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 148 probes: charging in 0, lid open in 148.

## Gates

- **Conditions**: passed. 7971 clock samples, 148 probes on AC.
- **Liveness**: passed. 21 of 21 blocks, ended completed; 0 of 2058 requests failed; 0 prompt lengths differ; ollama renders its own template: 294 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: mlx-lm-batched-no-cache 2.8/8, mlx-lm-batched-no-cache-twin 2.8/8, ullm 2.1/5, mlx-lm-batched 3.7/12, vllm-mlx 3.4/10, vllm-metal 3.4/5, ollama 4.6/11; swap never grew.
- **Twin**: passed. Sustained 1.0014 (limit 0.03).

## Regimes

Peak 0, Sustained 20, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| ullm | 0.728 [0.699, 0.756], 240/20 | 1.035 [1.015, 1.064], 240/20 | 0.948 [0.930, 0.961], 240/20 | 1.070 [1.056, 1.088], 20/20 |
| mlx-lm-batched | 0.996 [0.977, 1.012], 240/20, within noise | 0.995 [0.974, 1.013], 240/20, within noise | 0.996 [0.982, 1.007], 240/20, within noise | 0.999 [0.981, 1.022], 20/20, within noise |
| vllm-mlx | 0.745 [0.704, 0.795], 240/20 | 0.926 [0.899, 0.950], 240/20 | 0.872 [0.846, 0.907], 240/20 | 1.149 [1.113, 1.171], 20/20 |
| vllm-metal | 0.796 [0.759, 0.824], 240/20 | 0.977 [0.961, 0.989], 240/20 | 0.924 [0.915, 0.934], 240/20 | 1.083 [1.071, 1.097], 20/20 |
| ollama | 0.755 [0.737, 0.790], 240/20 | 1.514 [1.474, 1.563], 240/20 | 1.243 [1.215, 1.283], 240/20 | 0.795 [0.769, 0.811], 20/20 |
| mlx-lm-batched-no-cache-twin | 1.003 [0.990, 1.014], 240/20 | 1.001 [0.980, 1.019], 240/20 | 1.005 [0.990, 1.015], 240/20 | 1.009 [0.987, 1.015], 20/20 |
| floor | ±0.014 | ±0.020 | ±0.015 | ±0.015 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| mlx-lm-batched-no-cache | 240 | 1702.2, 3399.3, 3841.8 [3482.6, 4202.3] | 24.9, 32.8, 36.2 [34.1, 39.1] | 6319.2, 10171.3, 10671.9 [10539.1, 10904.4] | 9% [6%, 14%] | 618 MHz 47%, 338 MHz 20%, 796 MHz 20% |
| mlx-lm-batched-no-cache-twin | 240 | 1720.8, 3383.7, 4299.2 [3560.7, 4435.0] | 24.5, 32.5, 35.4 [33.3, 40.0] | 6330.8, 10305.2, 11037.9 [10769.5, 11249.4] | 11% [8%, 16%] | 618 MHz 49%, 796 MHz 22%, 338 MHz 19% |
| ullm | 240 | 1150.8, 2100.6, 2971.0 [2372.3, 3081.0] | 26.6, 34.7, 39.2 [35.6, 51.7] | 5802.1, 9722.1, 10449.9 [10013.8, 10658.6] | 36% [30%, 43%] | 618 MHz 49%, 796 MHz 22%, 338 MHz 17% |
| mlx-lm-batched | 240 | 1752.4, 3395.7, 4398.1 [3451.6, 4598.9] | 23.9, 32.4, 36.2 [32.9, 40.3] | 6007.8, 10078.0, 11236.5 [10482.4, 12398.2] | 11% [6%, 15%] | 618 MHz 46%, 796 MHz 22%, 338 MHz 18% |
| vllm-mlx | 240 | 1194.8, 2762.2, 3308.2 [2952.8, 3445.3] | 23.2, 32.1, 35.7 [33.3, 43.6] | 5406.9, 8734.7, 9984.1 [9547.5, 10232.0] | 33% [29%, 38%] | 618 MHz 48%, 796 MHz 33%, 928 MHz 9% |
| vllm-metal | 240 | 1256.5, 2616.0, 3197.1 [2788.1, 3346.7] | 25.0, 34.7, 39.1 [35.3, 43.8] | 5755.8, 9636.8, 10134.3 [9837.4, 10367.6] | 28% [22%, 34%] | 618 MHz 44%, 338 MHz 19%, 796 MHz 19% |
| ollama | 240 | 1240.2, 2277.3, 2839.3 [2375.9, 3147.2] | 37.3, 51.0, 58.0 [52.9, 62.4] | 7694.1, 13132.9, 15445.9 [13851.6, 15794.6] | 27% [22%, 32%] | 796 MHz 45%, 618 MHz 32%, 928 MHz 13% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| mlx-lm-batched-no-cache | 2106 | 19.15% | 2.79 |
| mlx-lm-batched-no-cache-twin | 1966 | 18.98% | 2.79 |
| ullm | 2103 | 22.42% | 2.11 |
| mlx-lm-batched | 2041 | 17.83% | 3.67 |
| vllm-mlx | 1824 | 20.02% | 3.41 |
| vllm-metal | 2099 | 21.62% | 3.39 |
| ollama | 1995 | 14.24% | 4.61 |
