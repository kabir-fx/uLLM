# VALID: m7-a-c16, concurrency 16

- Baseline `ullm` and its twin; engines `vllm-mlx`, `vllm-metal`, `ollama`. One server per chunk.
- 30 prompts and 16 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 41 probes: charging in 0, lid open in 41.

## Gates

- **Conditions**: passed. 4860 clock samples, 41 probes on AC.
- **Liveness**: passed. 8 of 8 blocks, ended completed; 0 of 1840 requests failed; 0 prompt lengths differ; ollama renders its own template: 368 prompt lengths differ, not gated.
- **Memory**: passed. peak GB of limit: ullm 4.9/7, ullm-twin 4.9/7, vllm-mlx 8.6/10, vllm-metal 3.4/5, ollama 6.2/11; swap never grew.
- **Twin**: passed. Sustained 0.9908 (limit 0.03).

## Regimes

Peak 0, Sustained 7, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `ullm`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| vllm-mlx | 2.099 [1.949, 2.396], 210/7 | 1.016 [0.985, 1.082], 210/7, within noise | 1.204 [1.138, 1.330], 210/7 | 0.828 [0.731, 0.881], 7/7 |
| vllm-metal | 1.314 [1.208, 1.429], 210/7 | 0.907 [0.854, 0.941], 210/7 | 0.958 [0.922, 1.035], 210/7 | 1.042 [0.974, 1.059], 7/7 |
| ollama | 1.321 [1.214, 1.467], 210/7 | 1.034 [0.970, 1.082], 210/7 | 1.049 [0.998, 1.105], 210/7 | 0.839 [0.820, 0.853], 7/7 |
| ullm-twin | 0.984 [0.971, 1.022], 210/7 | 0.991 [0.971, 1.020], 210/7 | 0.986 [0.973, 1.020], 210/7 | 1.014 [0.983, 1.035], 7/7 |
| floor | ±0.029 | ±0.029 | ±0.027 | ±0.035 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99]. Goodput: the share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval].

| Engine | Requests | TTFT | TPOT | E2E | Goodput | Clock mix |
|---|---|---|---|---|---|---|
| ullm | 210 | 1648.1, 11483.9, 12635.5 [12220.1, 13381.6] | 139.6, 212.2, 258.9 [207.7, 323.2] | 24701.8, 49185.3, 51518.1 [49419.6, 52544.0] | 1% [0%, 3%] | 928 MHz 36%, 796 MHz 35%, 1056 MHz 16% |
| ullm-twin | 210 | 1665.8, 11686.8, 12671.2 [12331.4, 13175.2] | 140.6, 213.3, 261.1 [220.0, 325.0] | 24975.0, 49254.4, 50446.4 [49649.3, 50975.3] | 1% [0%, 2%] | 928 MHz 38%, 796 MHz 36%, 1056 MHz 12% |
| vllm-mlx | 210 | 16456.3, 20182.6, 20744.7 [20002.4, 21191.3] | 135.8, 179.1, 197.5 [162.6, 227.8] | 30234.9, 58656.2, 66078.4 [58578.0, 66990.8] | 0% [0%, 0%] | 618 MHz 40%, 796 MHz 32%, 928 MHz 13% |
| vllm-metal | 210 | 4861.0, 12621.4, 13472.7 [12466.5, 13472.9] | 122.3, 166.1, 183.0 [173.8, 228.6] | 23585.4, 47596.7, 49408.7 [48348.7, 50159.0] | 0% [0%, 1%] | 796 MHz 55%, 928 MHz 22%, 618 MHz 15% |
| ollama | 210 | 2559.0, 13600.5, 14967.0 [13839.2, 15572.7] | 141.1, 210.8, 251.0 [201.1, 274.7] | 28543.9, 50876.3, 54092.5 [52864.8, 54950.7] | 0% [0%, 0%] | 796 MHz 38%, 618 MHz 28%, 928 MHz 19% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| ullm | 12459 | 49.22% | 4.87 |
| ullm-twin | 12584 | 49.39% | 4.87 |
| vllm-mlx | 2434 | 60.35% | 8.55 |
| vllm-metal | 3560 | 40.17% | 3.43 |
| ollama | 2791 | 67.06% | 6.24 |
