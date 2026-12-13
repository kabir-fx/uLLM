# Steps: m7-a-c4, concurrency 4, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Sustained: 20 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 240 |
| Measured span in prefill, decode, outside steps | 40.5%, 58.8%, 0.7% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 2041.9, 2553.4 |
| Gap between steps with a request live, ms, p50, p90 | 0.06, 0.36 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.304, 0.472 |
| Rows in a decode step, mean over steps | 3.39 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 1585 | 14.52, 20.85 |
| 2 | 813 | 21.07, 25.01 |
| 3 | 1083 | 25.88, 31.33 |
| 4 | 8803 | 28.48, 34.94 |
