# Steps: m7-a-r4, open loop at 0.568 requests/s, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Sustained: 9 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 216 |
| Measured span in prefill, decode, outside steps | 33.7%, 60.0%, 6.3% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1465.0, 1736.2 |
| Gap between steps with a request live, ms, p50, p90 | 0.09, 0.51 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.293, 0.516 |
| Rows in a decode step, mean over steps | 3.56 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 3568 | 12.42, 13.90 |
| 2 | 1867 | 14.66, 16.54 |
| 3 | 1208 | 17.95, 22.63 |
| 4 | 831 | 22.32, 26.64 |
| 5 | 836 | 28.41, 33.47 |
| 6 | 780 | 34.44, 37.99 |
| 7 | 389 | 41.70, 46.68 |
| 8 | 385 | 41.46, 46.15 |
| 9 | 257 | 49.61, 56.14 |
| 10 | 71 | 51.33, 77.52 |
| 11 | 143 | 59.88, 65.02 |
| 12 | 138 | 60.51, 66.10 |
| 13 | 62 | 70.76, 104.39 |
| 14 | 76 | 70.43, 74.67 |
| 15 | 47 | 71.36, 76.42 |
| 16 | 14 | 67.62, 72.77 |
