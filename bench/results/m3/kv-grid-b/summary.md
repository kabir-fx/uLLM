# ullm, concurrency 8

**smoke: not a B5 run.** Use it for before and after numbers only.

- Model: `mlx-community/Qwen3-0.6B-bf16`. Workload: `bench/workloads/b.json`, 64 requests, `max_tokens` from the workload, `chat_template_kwargs` {'enable_thinking': False}, temperature 0.0.
- Warm-up: 0 requests, discarded. Repeats: 1, cooldown 120 s.
- Commit `8f2b083497f6`. Apple M4, 10 cores, 16 GB, macOS 27.2.1.
- Power: AC True, battery 62%, Low Power Mode False. `powermetrics`: not logged. `/metrics`: snapshot taken.

| Repeat | Requests | Failed | Prompt mismatches | Output tok/s | TTFT p50 | TTFT p99 | TPOT p50 | TPOT p99 | E2E p50 | E2E p99 |
|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 64 | 0 | 0 | 132.3 | 234.7 | 1994.8 | 56.6 | 72.0 | 9515.2 | 18141.3 |
| **median** | | | | 132.3 | 234.7 | 1994.8 | 56.6 | 72.0 | 9515.2 | 18141.3 |

Times in ms. TPOT = (last chunk - first chunk) / (completion tokens - 1). Percentiles by nearest rank over one repeat's successful requests.

![TTFT and TPOT distributions](latency.svg)
