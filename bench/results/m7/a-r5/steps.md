# Steps: m7-a-r5, open loop at 0.709 requests/s, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Sustained: 9 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 216 |
| Measured span in prefill, decode, outside steps | 36.9%, 60.1%, 3.0% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1430.7, 1630.1 |
| Gap between steps with a request live, ms, p50, p90 | 0.13, 0.72 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.347, 0.530 |
| Rows in a decode step, mean over steps | 5.13 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 1848 | 12.61, 13.54 |
| 2 | 1237 | 15.04, 17.76 |
| 3 | 795 | 18.56, 23.39 |
| 4 | 341 | 22.59, 25.76 |
| 5 | 420 | 27.44, 30.15 |
| 6 | 440 | 33.73, 36.97 |
| 7 | 299 | 41.94, 45.81 |
| 8 | 345 | 41.60, 44.70 |
| 9 | 379 | 48.77, 54.78 |
| 10 | 199 | 51.38, 57.41 |
| 11 | 149 | 58.24, 84.72 |
| 12 | 232 | 60.85, 72.57 |
| 13 | 134 | 67.31, 102.42 |
| 14 | 218 | 68.51, 76.70 |
| 15 | 87 | 69.67, 105.86 |
| 16 | 271 | 69.20, 75.07 |
