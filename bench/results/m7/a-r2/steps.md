# Steps: m7-a-r2, open loop at 0.284 requests/s, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Peak: 1 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 24 |
| Measured span in prefill, decode, outside steps | 11.7%, 37.4%, 50.9% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1140.8, 1240.1 |
| Gap between steps with a request live, ms, p50, p90 | 0.06, 0.11 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.000, 0.245 |
| Rows in a decode step, mean over steps | 1.34 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 2082 | 12.50, 13.12 |
| 2 | 699 | 14.04, 14.75 |
| 3 | 147 | 15.76, 16.57 |

## Sustained: 3 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 72 |
| Measured span in prefill, decode, outside steps | 19.9%, 49.1%, 31.0% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1302.2, 1897.8 |
| Gap between steps with a request live, ms, p50, p90 | 0.07, 0.17 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.105, 0.419 |
| Rows in a decode step, mean over steps | 1.81 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 3641 | 12.71, 13.62 |
| 2 | 2252 | 14.33, 18.43 |
| 3 | 595 | 20.19, 25.84 |
| 4 | 254 | 23.33, 27.48 |
| 5 | 40 | 27.11, 40.82 |
| 6 | 87 | 32.74, 38.27 |
| 7 | 84 | 41.96, 48.39 |
| 8 | 54 | 40.20, 42.61 |
