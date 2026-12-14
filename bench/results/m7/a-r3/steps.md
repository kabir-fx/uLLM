# Steps: m7-a-r3, open loop at 0.426 requests/s, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Peak: 1 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 24 |
| Measured span in prefill, decode, outside steps | 17.2%, 47.2%, 35.6% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1120.8, 1256.0 |
| Gap between steps with a request live, ms, p50, p90 | 0.06, 0.11 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.000, 0.275 |
| Rows in a decode step, mean over steps | 1.62 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 1504 | 12.27, 12.92 |
| 2 | 427 | 13.76, 14.49 |
| 3 | 421 | 15.78, 16.20 |
| 4 | 75 | 19.03, 19.95 |

## Sustained: 8 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 192 |
| Measured span in prefill, decode, outside steps | 28.7%, 56.3%, 15.1% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1468.5, 2118.7 |
| Gap between steps with a request live, ms, p50, p90 | 0.07, 0.28 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.232, 0.488 |
| Rows in a decode step, mean over steps | 2.32 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 6324 | 13.03, 14.45 |
| 2 | 3590 | 15.14, 18.42 |
| 3 | 1786 | 18.45, 23.47 |
| 4 | 881 | 23.42, 28.83 |
| 5 | 464 | 28.15, 31.83 |
| 6 | 636 | 34.50, 40.70 |
| 7 | 178 | 40.65, 45.47 |
| 8 | 63 | 42.76, 47.39 |
| 9 | 48 | 54.90, 59.24 |
| 10 | 70 | 55.09, 59.73 |
| 11 | 91 | 62.21, 65.48 |
| 12 | 5 | 60.72, 94.08 |
| 13 | 23 | 68.39, 72.11 |
| 14 | 9 | 74.17, 118.72 |
