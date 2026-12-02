# Routing: m5-b, VALID

Each engine is the router in front of two `ullm serve` replicas, with the policy its name gives. The replicas share one GPU, so routing adds no throughput here: no throughput claim. From the cache is the share of prompt tokens that the replicas reported as cached. Each chunk starts a new stack, so every chunk starts with cold caches. Each row pools a regime's blocks; times in ms.

## Sustained, 9 blocks

| Engine | Requests | Failed | Prompt tokens, mean | From the cache | TTFT p50 | TTFT p99 |
|---|---|---|---|---|---|---|
| round-robin | 216 | 0 | 3,129 | 99.2% | 281 | 430 |
| round-robin-twin | 216 | 0 | 3,129 | 99.2% | 273 | 405 |
| prefix | 216 | 0 | 3,129 | 99.2% | 216 | 492 |
