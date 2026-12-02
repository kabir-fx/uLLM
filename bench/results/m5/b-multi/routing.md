# Routing: m5-b-multi, DISCARDED

Each engine is the router in front of two `ullm serve` replicas, with the policy its name gives. The replicas share one GPU, so routing adds no throughput here: no throughput claim. From the cache is the share of prompt tokens that the replicas reported as cached. Each chunk starts a new stack, so every chunk starts with cold caches. Each row pools a regime's blocks; times in ms.

## Sustained, 10 blocks

| Engine | Requests | Failed | Prompt tokens, mean | From the cache | TTFT p50 | TTFT p99 |
|---|---|---|---|---|---|---|
| round-robin | 240 | 0 | 3,110 | 45.3% | 2733 | 11693 |
| round-robin-twin | 240 | 0 | 3,110 | 43.1% | 3567 | 12046 |
| prefix | 240 | 0 | 3,110 | 70.3% | 375 | 10880 |
