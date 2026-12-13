# Steps: m7-a-c1, concurrency 1, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Sustained: 20 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 240 |
| Measured span in prefill, decode, outside steps | 32.4%, 67.2%, 0.5% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 3004.8, 3600.5 |
| Gap between steps with a request live, ms, p50, p90 | 0.03, 0.06 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.000, 0.000 |
| Rows in a decode step, mean over steps | 1.00 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 41875 | 13.99, 21.82 |
