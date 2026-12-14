Ratio to `mlx-lm-batched-no-cache`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s. A gap inside its session's twin floor reads within noise.

- c1, VALID, one server per chunk
  - Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 24%, Low Power Mode False. Over 169 probes: charging in 74, lid open in 169.
- c2, VALID, one server per chunk
  - Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 148 probes: charging in 0, lid open in 148.
- c4, VALID, one server per chunk
  - Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 148 probes: charging in 0, lid open in 148.
- c8, VALID, one server per chunk
  - Commit `e9ad8579ca2e`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 32%, Low Power Mode False. Over 71 probes: charging in 49, lid open in 71.

### Sustained: TTFT, ratio to `mlx-lm-batched-no-cache`

| Engine | c1 | c2 | c4 | c8 |
|---|---|---|---|---|
| ullm | 0.950 [0.934, 0.975], 240/20 | 0.728 [0.699, 0.756], 240/20 | 0.617 [0.571, 0.657], 240/20 | 0.556 [0.520, 0.585], 216/9 |
| mlx-lm-batched | 1.001 [0.989, 1.015], 240/20, within noise | 0.996 [0.977, 1.012], 240/20, within noise | 1.004 [0.986, 1.011], 240/20, within noise | 0.999 [0.931, 1.042], 216/9, within noise |
| vllm-mlx | 0.980 [0.968, 1.002], 240/20 | 0.745 [0.704, 0.795], 240/20 | 0.784 [0.751, 0.861], 240/20 | 1.007 [0.985, 1.039], 216/9, within noise |
| vllm-metal | 0.961 [0.923, 0.991], 240/20 | 0.796 [0.759, 0.824], 240/20 | 0.747 [0.690, 0.775], 240/20 | 0.750 [0.709, 0.789], 216/9 |
| ollama | 0.931 [0.913, 0.955], 240/20 | 0.755 [0.737, 0.790], 240/20 | 0.749 [0.700, 0.794], 240/20 | 0.795 [0.756, 0.821], 216/9 |
| mlx-lm-sequential-no-cache | 0.972 [0.960, 0.984], 240/20 | not run | not run | not run |
| mlx-lm-batched-no-cache-twin | 1.004 [0.988, 1.015], 240/20 | 1.003 [0.990, 1.014], 240/20 | 0.989 [0.963, 1.011], 240/20 | 0.998 [0.913, 1.061], 216/9 |

### Sustained: TPOT, ratio to `mlx-lm-batched-no-cache`

| Engine | c1 | c2 | c4 | c8 |
|---|---|---|---|---|
| ullm | 1.017 [1.005, 1.040], 240/20, within noise | 1.035 [1.015, 1.064], 240/20 | 1.079 [1.039, 1.107], 240/20 | 0.988 [0.959, 1.023], 216/9, within noise |
| mlx-lm-batched | 1.001 [0.991, 1.012], 240/20, within noise | 0.995 [0.974, 1.013], 240/20, within noise | 0.993 [0.960, 1.017], 240/20, within noise | 0.983 [0.950, 1.039], 216/9, within noise |
| vllm-mlx | 0.987 [0.966, 1.010], 240/20, within noise | 0.926 [0.899, 0.950], 240/20 | 0.943 [0.919, 0.965], 240/20 | 0.947 [0.915, 0.992], 216/9, within noise |
| vllm-metal | 0.916 [0.904, 0.935], 240/20 | 0.977 [0.961, 0.989], 240/20 | 1.009 [0.984, 1.043], 240/20, within noise | 1.012 [0.969, 1.051], 216/9, within noise |
| ollama | 1.256 [1.230, 1.298], 240/20 | 1.514 [1.474, 1.563], 240/20 | 1.571 [1.500, 1.601], 240/20 | 1.695 [1.617, 1.757], 216/9 |
| mlx-lm-sequential-no-cache | 0.994 [0.985, 1.002], 240/20, within noise | not run | not run | not run |
| mlx-lm-batched-no-cache-twin | 1.001 [0.996, 1.017], 240/20 | 1.001 [0.980, 1.019], 240/20 | 0.988 [0.972, 1.008], 240/20 | 0.991 [0.946, 1.063], 216/9 |

### Sustained: E2E, ratio to `mlx-lm-batched-no-cache`

| Engine | c1 | c2 | c4 | c8 |
|---|---|---|---|---|
| ullm | 0.987 [0.970, 1.018], 240/20, within noise | 0.948 [0.930, 0.961], 240/20 | 0.943 [0.930, 0.954], 240/20 | 0.906 [0.875, 0.917], 216/9 |
| mlx-lm-batched | 1.000 [0.986, 1.013], 240/20, within noise | 0.996 [0.982, 1.007], 240/20, within noise | 0.999 [0.972, 1.018], 240/20, within noise | 0.994 [0.945, 1.048], 216/9, within noise |
| vllm-mlx | 0.984 [0.962, 1.003], 240/20, within noise | 0.872 [0.846, 0.907], 240/20 | 0.917 [0.883, 0.938], 240/20 | 0.972 [0.934, 0.994], 216/9, within noise |
| vllm-metal | 0.930 [0.906, 0.955], 240/20 | 0.924 [0.915, 0.934], 240/20 | 0.919 [0.877, 0.946], 240/20 | 0.929 [0.913, 0.986], 216/9, within noise |
| ollama | 1.135 [1.115, 1.168], 240/20 | 1.243 [1.215, 1.283], 240/20 | 1.298 [1.234, 1.335], 240/20 | 1.457 [1.425, 1.577], 216/9 |
| mlx-lm-sequential-no-cache | 0.985 [0.971, 0.994], 240/20, within noise | not run | not run | not run |
| mlx-lm-batched-no-cache-twin | 1.003 [0.990, 1.018], 240/20 | 1.005 [0.990, 1.015], 240/20 | 0.996 [0.980, 1.009], 240/20 | 0.992 [0.924, 1.065], 216/9 |

### Sustained: Output tok/s, ratio to `mlx-lm-batched-no-cache`

| Engine | c1 | c2 | c4 | c8 |
|---|---|---|---|---|
| ullm | 1.022 [0.977, 1.040], 20/20 | 1.070 [1.056, 1.088], 20/20 | 1.056 [1.044, 1.071], 20/20 | 1.093 [1.084, 1.132], 9/9, within noise |
| mlx-lm-batched | 1.002 [0.979, 1.026], 20/20, within noise | 0.999 [0.981, 1.022], 20/20, within noise | 0.995 [0.969, 1.025], 20/20, within noise | 1.016 [0.952, 1.075], 9/9, within noise |
| vllm-mlx | 1.021 [0.992, 1.048], 20/20 | 1.149 [1.113, 1.171], 20/20 | 1.099 [1.078, 1.115], 20/20 | 1.009 [0.990, 1.111], 9/9, within noise |
| vllm-metal | 1.083 [1.041, 1.109], 20/20 | 1.083 [1.071, 1.097], 20/20 | 1.063 [1.042, 1.114], 20/20 | 1.074 [0.971, 1.110], 9/9, within noise |
| ollama | 0.880 [0.868, 0.906], 20/20 | 0.795 [0.769, 0.811], 20/20 | 0.767 [0.741, 0.810], 20/20 | 0.706 [0.650, 0.738], 9/9 |
| mlx-lm-sequential-no-cache | 1.017 [0.993, 1.023], 20/20 | not run | not run | not run |
| mlx-lm-batched-no-cache-twin | 0.998 [0.993, 1.010], 20/20 | 1.009 [0.987, 1.015], 20/20 | 1.007 [0.991, 1.033], 20/20 | 1.005 [0.916, 1.123], 9/9 |

### Sustained: Goodput

The share of requests with TTFT ≤ 1000 ms and TPOT ≤ 50 ms [95% block-bootstrap interval]. Absolute, not a ratio.

| Engine | c1 | c2 | c4 | c8 |
|---|---|---|---|---|
| mlx-lm-batched-no-cache | 19% [15%, 24%] | 9% [6%, 14%] | 8% [5%, 10%] | 0% [0%, 0%] |
| ullm | 22% [17%, 30%] | 36% [30%, 43%] | 35% [32%, 39%] | 6% [3%, 8%] |
| mlx-lm-batched | 20% [16%, 25%] | 11% [6%, 15%] | 5% [2%, 8%] | 0% [0%, 0%] |
| vllm-mlx | 22% [16%, 28%] | 33% [29%, 38%] | 30% [25%, 36%] | 2% [0%, 4%] |
| vllm-metal | 24% [19%, 30%] | 28% [22%, 34%] | 30% [22%, 38%] | 4% [2%, 6%] |
| ollama | 22% [18%, 27%] | 27% [22%, 32%] | 5% [2%, 8%] | 0% [0%, 1%] |
| mlx-lm-sequential-no-cache | 20% [16%, 24%] | not run | not run | not run |
| mlx-lm-batched-no-cache-twin | 21% [16%, 27%] | 11% [8%, 16%] | 8% [5%, 12%] | 1% [0%, 3%] |
