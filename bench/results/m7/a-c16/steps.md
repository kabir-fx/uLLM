# Steps: m7-a-c16, concurrency 16, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Sustained: 7 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 210 |
| Measured span in prefill, decode, outside steps | 41.5%, 56.8%, 1.6% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1725.1, 1928.0 |
| Gap between steps with a request live, ms, p50, p90 | 0.67, 0.99 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.350, 0.527 |
| Rows in a decode step, mean over steps | 11.44 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 128 | 12.44, 14.01 |
| 2 | 131 | 17.77, 19.35 |
| 3 | 215 | 19.77, 24.33 |
| 4 | 145 | 30.05, 31.17 |
| 5 | 107 | 35.90, 38.70 |
| 6 | 66 | 43.15, 50.45 |
| 7 | 131 | 52.81, 54.99 |
| 8 | 136 | 53.55, 57.42 |
| 9 | 90 | 60.47, 64.84 |
| 10 | 49 | 58.72, 77.31 |
| 11 | 82 | 65.14, 75.99 |
| 12 | 92 | 78.01, 96.23 |
| 13 | 91 | 94.72, 106.40 |
| 14 | 53 | 97.46, 112.89 |
| 15 | 126 | 115.35, 122.20 |
| 16 | 1560 | 88.31, 96.23 |
