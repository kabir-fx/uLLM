# Steps: m7-a-c2, concurrency 2, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Sustained: 20 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 240 |
| Measured span in prefill, decode, outside steps | 37.1%, 62.4%, 0.5% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 2474.1, 3073.8 |
| Gap between steps with a request live, ms, p50, p90 | 0.04, 0.09 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.209, 0.405 |
| Rows in a decode step, mean over steps | 1.90 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 2204 | 13.91, 21.59 |
| 2 | 19813 | 19.65, 27.81 |
