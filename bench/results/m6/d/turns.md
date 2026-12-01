# Workload D per turn: m6-d, VALID

22 requests in 9 agent sessions, recorded with opencode 1.19.6 on mlx-community/Qwen3-8B-4bit@545dc4251c05440727734bcd94334791f6ab0192 on ullm serve at c6ef186, replayed at their recorded offsets. The history holds the capture model's replies, not the replayed model's, so a turn's cache can hold the turn before's prompt but not its reply: the share from the cache is a lower bound on a live agent's. TTFT is the first text chunk; a reply that opens with a tool call shows no first token to the client and is counted but not timed. Each row pools a regime's blocks; times in ms.

## Peak, 3 blocks

| Turns | Engine | Requests | Failed | Prompt tokens, mean | From the cache | TTFT p50 | TTFT p99 | Timed |
|---|---|---|---|---|---|---|---|---|
| 1 | ullm-cache-off | 27 | 0 | 4,623 | 0.0% | 274 | 6861 | 15 |
| 2-4 | ullm-cache-off | 33 | 0 | 11,474 | 0.0% | 10151 | 14023 | 27 |
| 5-9 | ullm-cache-off | 6 | 0 | 9,668 | 0.0% | 6551 | 6989 | 6 |
| all | ullm-cache-off | 66 | 0 | 8,507 | 0.0% | 6551 | 14023 | 48 |
| 1 | ullm-cache-off-twin | 27 | 0 | 4,623 | 0.0% | 274 | 6872 | 15 |
| 2-4 | ullm-cache-off-twin | 33 | 0 | 11,474 | 0.0% | 10161 | 14034 | 27 |
| 5-9 | ullm-cache-off-twin | 6 | 0 | 9,668 | 0.0% | 6607 | 6981 | 6 |
| all | ullm-cache-off-twin | 66 | 0 | 8,507 | 0.0% | 6607 | 14034 | 48 |
| 1 | ullm-cache-on | 27 | 0 | 4,623 | 32.1% | 106 | 6125 | 15 |
| 2-4 | ullm-cache-on | 33 | 0 | 11,474 | 82.4% | 897 | 7950 | 27 |
| 5-9 | ullm-cache-on | 6 | 0 | 9,668 | 97.8% | 333 | 632 | 6 |
| all | ullm-cache-on | 66 | 0 | 8,507 | 72.8% | 632 | 7950 | 48 |
