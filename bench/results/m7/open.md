Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s. A gap inside its session's twin floor reads within noise.

- 0.142/s, VALID, one server per chunk
  - Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 78%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 31.
- 0.284/s, VALID, one server per chunk
  - Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 0.
- 0.426/s, VALID, one server per chunk
  - Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 61.
- 0.568/s, VALID, one server per chunk
  - Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 61.
- 0.709/s, VALID, one server per chunk
  - Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 61 probes: charging in 0, lid open in 61.

### Peak: TTFT, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.142/s | 0.284/s | 0.426/s |
|---|---|---|---|
| ullm | 0.887 [0.842, 0.931], 72/3 | 0.856 no interval, 24/1, within noise | 0.812 no interval, 24/1, within noise |
| vllm-mlx | 1.000 [0.978, 1.002], 72/3, within noise | 0.916 no interval, 24/1, within noise | 0.948 no interval, 24/1, within noise |
| vllm-metal | 1.015 [0.971, 1.041], 72/3 | 0.925 no interval, 24/1, within noise | 0.826 no interval, 24/1, within noise |
| ollama | 0.896 [0.864, 0.930], 72/3 | 0.852 no interval, 24/1, within noise | 0.872 no interval, 24/1, within noise |
| mlx-lm-batched-no-cache-twin | 0.996 [0.988, 1.003], 72/3 | 0.995 no interval, 24/1 | 1.026 no interval, 24/1 |

### Peak: TPOT, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.142/s | 0.284/s | 0.426/s |
|---|---|---|---|
| ullm | 1.022 [1.011, 1.026], 72/3 | 1.035 no interval, 24/1, within noise | 1.004 no interval, 24/1, within noise |
| vllm-mlx | 0.913 [0.874, 0.925], 72/3 | 0.888 no interval, 24/1, within noise | 0.860 no interval, 24/1, within noise |
| vllm-metal | 0.901 [0.877, 0.935], 72/3 | 0.899 no interval, 24/1, within noise | 0.875 no interval, 24/1, within noise |
| ollama | 1.209 [1.167, 1.264], 72/3 | 1.568 no interval, 24/1, within noise | 1.449 no interval, 24/1, within noise |
| mlx-lm-batched-no-cache-twin | 1.000 [0.998, 1.002], 72/3 | 1.003 no interval, 24/1 | 1.003 no interval, 24/1 |

### Peak: E2E, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.142/s | 0.284/s | 0.426/s |
|---|---|---|---|
| ullm | 0.983 [0.976, 0.989], 72/3 | 0.985 no interval, 24/1, within noise | 0.943 no interval, 24/1, within noise |
| vllm-mlx | 0.930 [0.890, 0.946], 72/3 | 0.886 no interval, 24/1, within noise | 0.866 no interval, 24/1, within noise |
| vllm-metal | 0.912 [0.907, 0.926], 72/3 | 0.899 no interval, 24/1, within noise | 0.855 no interval, 24/1, within noise |
| ollama | 1.118 [1.087, 1.169], 72/3 | 1.354 no interval, 24/1, within noise | 1.244 no interval, 24/1, within noise |
| mlx-lm-batched-no-cache-twin | 0.998 [0.995, 1.005], 72/3 | 1.006 no interval, 24/1 | 1.011 no interval, 24/1 |

### Peak: Output tok/s, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.142/s | 0.284/s | 0.426/s |
|---|---|---|---|
| ullm | 1.000 [0.999, 1.007], 3/3, within noise | 1.010 no interval, 1/1, within noise | 1.012 no interval, 1/1, within noise |
| vllm-mlx | 1.004 [1.001, 1.008], 3/3 | 1.012 no interval, 1/1, within noise | 1.014 no interval, 1/1, within noise |
| vllm-metal | 1.000 [0.984, 1.004], 3/3, within noise | 1.021 no interval, 1/1, within noise | 1.022 no interval, 1/1, within noise |
| ollama | 0.999 [0.978, 1.012], 3/3 | 0.995 no interval, 1/1, within noise | 0.994 no interval, 1/1, within noise |
| mlx-lm-batched-no-cache-twin | 1.000 [1.000, 1.000], 3/3 | 1.000 no interval, 1/1 | 0.998 no interval, 1/1 |

### Peak: Goodput

The share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval]. Absolute, not a ratio.

| Engine | 0.142/s | 0.284/s | 0.426/s |
|---|---|---|---|
| mlx-lm-batched-no-cache | 85% [83%, 88%] | 96% | 79% |
| ullm | 96% [92%, 100%] | 100% | 100% |
| vllm-mlx | 86% [83%, 92%] | 100% | 100% |
| vllm-metal | 88% [83%, 92%] | 100% | 100% |
| ollama | 92% [92%, 92%] | 100% | 62% |
| mlx-lm-batched-no-cache-twin | 85% [83%, 88%] | 96% | 83% |

### Sustained: TTFT, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.284/s | 0.426/s | 0.568/s | 0.709/s |
|---|---|---|---|---|
| ullm | 0.571 [0.449, 0.881], 72/3 | 0.408 [0.249, 0.541], 192/8 | 0.227 [0.143, 0.341], 216/9 | 0.119 [0.095, 0.171], 216/9 |
| vllm-mlx | 0.732 [0.640, 0.931], 72/3 | 0.653 [0.471, 0.745], 192/8 | 0.516 [0.379, 0.644], 216/9 | 0.350 [0.300, 0.464], 216/9 |
| vllm-metal | 0.630 [0.552, 0.761], 72/3 | 0.505 [0.323, 0.637], 192/8 | 0.317 [0.220, 0.453], 216/9 | 0.196 [0.158, 0.261], 216/9 |
| ollama | 0.742 [0.518, 1.112], 72/3 | 0.583 [0.360, 0.768], 192/8 | 0.323 [0.209, 0.440], 216/9 | 0.176 [0.143, 0.250], 216/9 |
| mlx-lm-batched-no-cache-twin | 0.998 [0.987, 1.023], 72/3 | 0.985 [0.964, 1.014], 192/8 | 1.004 [0.980, 1.069], 216/9 | 1.035 [1.007, 1.045], 216/9 |

### Sustained: TPOT, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.284/s | 0.426/s | 0.568/s | 0.709/s |
|---|---|---|---|---|
| ullm | 1.011 [0.789, 1.045], 72/3, within noise | 0.920 [0.778, 0.980], 192/8 | 0.782 [0.544, 0.863], 216/9 | 0.850 [0.758, 1.001], 216/9 |
| vllm-mlx | 0.925 [0.764, 1.354], 72/3 | 0.904 [0.784, 0.989], 192/8 | 0.827 [0.711, 0.940], 216/9 | 0.856 [0.774, 0.970], 216/9 |
| vllm-metal | 0.865 [0.765, 0.873], 72/3 | 0.745 [0.616, 0.839], 192/8 | 0.577 [0.438, 0.753], 216/9 | 0.709 [0.559, 0.852], 216/9 |
| ollama | 2.369 [1.583, 3.685], 72/3 | 1.981 [1.430, 2.464], 192/8 | 1.366 [1.184, 1.672], 216/9 | 1.114 [1.009, 1.258], 216/9 |
| mlx-lm-batched-no-cache-twin | 0.999 [0.987, 1.012], 72/3 | 0.996 [0.987, 1.029], 192/8 | 0.986 [0.969, 1.004], 216/9 | 1.010 [0.984, 1.019], 216/9 |

### Sustained: E2E, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.284/s | 0.426/s | 0.568/s | 0.709/s |
|---|---|---|---|---|
| ullm | 0.877 [0.628, 0.994], 72/3 | 0.696 [0.494, 0.810], 192/8 | 0.546 [0.468, 0.649], 216/9 | 0.556 [0.502, 0.595], 216/9 |
| vllm-mlx | 0.890 [0.731, 0.951], 72/3 | 0.809 [0.629, 0.904], 192/8 | 0.686 [0.632, 0.746], 216/9 | 0.655 [0.631, 0.697], 216/9 |
| vllm-metal | 0.770 [0.602, 0.862], 72/3 | 0.611 [0.471, 0.708], 192/8 | 0.470 [0.391, 0.567], 216/9 | 0.471 [0.385, 0.533], 216/9 |
| ollama | 1.895 [1.230, 2.152], 72/3 | 1.437 [1.020, 1.887], 192/8 | 1.036 [0.812, 1.331], 216/9, within noise | 0.736 [0.659, 0.830], 216/9 |
| mlx-lm-batched-no-cache-twin | 1.003 [0.986, 1.014], 72/3 | 0.983 [0.977, 1.012], 192/8 | 0.989 [0.967, 1.041], 216/9 | 1.023 [0.989, 1.031], 216/9 |

### Sustained: Output tok/s, ratio to `mlx-lm-batched-no-cache`

| Engine | 0.284/s | 0.426/s | 0.568/s | 0.709/s |
|---|---|---|---|---|
| ullm | 1.000 [0.998, 1.014], 3/3, within noise | 1.035 [1.012, 1.104], 8/8 | 1.140 [1.069, 1.237], 9/9 | 1.259 [1.181, 1.405], 9/9 |
| vllm-mlx | 1.003 [1.002, 1.011], 3/3, within noise | 1.037 [0.997, 1.063], 8/8 | 1.089 [1.034, 1.157], 9/9 | 1.179 [1.137, 1.257], 9/9 |
| vllm-metal | 1.003 [1.002, 1.012], 3/3, within noise | 1.025 [1.012, 1.103], 8/8 | 1.146 [1.080, 1.350], 9/9 | 1.305 [1.266, 1.483], 9/9 |
| ollama | 0.955 [0.955, 1.002], 3/3 | 0.918 [0.870, 0.945], 8/8 | 0.912 [0.837, 1.072], 9/9 | 1.075 [1.021, 1.139], 9/9 |
| mlx-lm-batched-no-cache-twin | 0.999 [0.996, 1.000], 3/3 | 1.005 [0.999, 1.015], 8/8 | 1.002 [0.963, 1.016], 9/9 | 0.981 [0.964, 1.013], 9/9 |

### Sustained: Goodput

The share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval]. Absolute, not a ratio.

| Engine | 0.284/s | 0.426/s | 0.568/s | 0.709/s |
|---|---|---|---|---|
| mlx-lm-batched-no-cache | 43% [21%, 62%] | 24% [14%, 33%] | 7% [3%, 12%] | 4% [2%, 6%] |
| ullm | 74% [54%, 88%] | 55% [43%, 67%] | 34% [25%, 44%] | 15% [9%, 21%] |
| vllm-mlx | 61% [38%, 79%] | 35% [23%, 47%] | 14% [9%, 18%] | 6% [2%, 10%] |
| vllm-metal | 69% [50%, 83%] | 50% [39%, 60%] | 35% [25%, 44%] | 17% [10%, 23%] |
| ollama | 35% [29%, 42%] | 9% [4%, 16%] | 7% [3%, 12%] | 4% [1%, 9%] |
| mlx-lm-batched-no-cache-twin | 42% [25%, 58%] | 24% [14%, 35%] | 9% [4%, 14%] | 4% [2%, 6%] |
