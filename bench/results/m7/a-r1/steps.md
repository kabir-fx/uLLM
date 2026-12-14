# Steps: m7-a-r1, open loop at 0.142 requests/s, VALID

`ullm` from `ullm-<block>.jsonl.gz`. A step counts when it starts and ends inside the client's measured span of its chunk, so warm-up requests never count. Step time includes packing the batch KV, the forward pass and sampling.

## Peak: 3 blocks, 0 events dropped

| Figure | Value |
|---|---|
| Requests | 72 |
| Measured span in prefill, decode, outside steps | 7.5%, 26.2%, 66.2% |
| Prefill, ms per 1,000 prompt tokens, p50, p90 | 1150.8, 1233.0 |
| Gap between steps with a request live, ms, p50, p90 | 0.06, 0.08 |
| Others' prefill as a share of a request's decode span, p50, p90 | 0.000, 0.179 |
| Rows in a decode step, mean over steps | 1.20 |

| Rows | Decode steps | Step ms, p50, p90 |
|---|---|---|
| 1 | 8008 | 12.33, 13.03 |
| 2 | 1732 | 13.85, 14.72 |
| 3 | 109 | 15.71, 16.57 |
