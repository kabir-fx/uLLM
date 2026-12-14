# Steps: m7-a-c8, concurrency 8, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Sustained: 9 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 216 |
| Measured span in prefill, decode, outside steps | 40.6%, 58.0%, 1.5% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1980.7, 2376.2 |
| Gap between steps with a request live, ms, p50, p90 | 0.45, 0.73 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.347, 0.467 |
| Rows in a decode step, mean over steps | 6.52 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 284 | 14.79, 19.54 |
| 2 | 478 | 18.95, 25.83 |
| 3 | 304 | 24.77, 28.99 |
| 4 | 154 | 30.14, 35.37 |
| 5 | 224 | 39.25, 42.84 |
| 6 | 282 | 43.23, 50.90 |
| 7 | 344 | 56.52, 70.04 |
| 8 | 3736 | 53.44, 62.62 |
