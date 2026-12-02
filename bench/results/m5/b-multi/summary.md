# DISCARDED: m5-b-multi, concurrency 4

- Baseline `round-robin` and its twin; engines `prefix`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 600 s; seed 0.
- Commit `a06fde869fbe`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 31 probes: charging in 0, lid open in 31.

## Gates

- **Conditions**: passed. 4431 clock samples, 31 probes on AC.
- **Liveness**: passed. 10 of 10 blocks, ended completed; 0 of 960 requests failed; 0 prompt lengths differ.
- **Memory**: FAILED. swap grew 1018.50 MB above the first probe's.
- **Twin**: FAILED. Sustained twin TPOT median 1.0355, off by 3.55%.

## Regimes

Peak 0, Sustained 10, Transition 0 blocks. Transition blocks are in raw.jsonl and in no table.

## Sustained

Ratio to `round-robin`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.

| Engine | TTFT | TPOT | E2E | Output tok/s |
|---|---|---|---|---|
| prefix | 0.876 [0.808, 0.937], 240/10, within noise | 0.884 [0.803, 0.975], 240/10, within noise | 0.844 [0.774, 0.939], 240/10 | 1.204 [1.161, 1.354], 10/10 |
| round-robin-twin | 1.049 [0.997, 1.165], 240/10 | 1.035 [0.980, 1.127], 240/10 | 1.048 [0.986, 1.139], 240/10 | 0.972 [0.900, 1.008], 10/10 |
| floor | ±0.165 | ±0.127 | ±0.139 | ±0.100 |

Absolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].

| Engine | Requests | TTFT | TPOT | E2E | Clock mix |
|---|---|---|---|---|---|
| round-robin | 240 | 2733.4, 7934.7, 11692.8 [9905.5, 11769.9] | 76.2, 123.6, 139.5 [130.0, 141.6] | 15282.6, 31839.7, 36498.5 [35021.7, 41300.3] | 618 MHz 42%, 796 MHz 20%, 338 MHz 18% |
| round-robin-twin | 240 | 3566.9, 10218.7, 12046.3 [10296.5, 12228.4] | 80.7, 138.7, 180.8 [144.8, 235.2] | 15941.8, 32761.9, 39565.0 [36440.9, 47595.1] | 618 MHz 47%, 338 MHz 27%, 796 MHz 17% |
| prefix | 240 | 375.2, 7694.9, 10879.9 [9272.3, 10934.8] | 66.4, 106.8, 163.0 [127.8, 205.3] | 12309.1, 25101.8, 33849.4 [28843.8, 35752.6] | 618 MHz 47%, 338 MHz 22%, 796 MHz 19% |

Streams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.

| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |
|---|---|---|---|
| round-robin | 6738 | 40.19% | 10.81 |
| round-robin-twin | 9869 | 42.62% | 10.85 |
| prefix | 5473 | 27.54% | 10.02 |
