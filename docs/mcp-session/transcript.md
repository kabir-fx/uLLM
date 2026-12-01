# Claude Code uses `ullm mcp`

## Prompt

You are connected to a running uLLM through the ullm MCP tools. Use only those tools.
1. Which replicas run behind the router, and with what admission limits?
2. How full is each replica's KV pool, and which requests are active or ended recently?
3. What is the latest committed benchmark run? Summarise it in two sentences.
4. Lower max_num_seqs on the second replica to 4, then confirm the change with config.

### Tool call: `mcp__ullm__config`

```json
{}
```

### Tool call: `mcp__ullm__kv`

```json
{}
```

### Tool result

```json
{"url":"http://127.0.0.1:8000","router":[{"replica":"http://127.0.0.1:8001","healthy":true,"in_flight":1,"breaker":"closed"},{"replica":"http://127.0.0.1:8002","healthy":true,"in_flight":0,"breaker":"closed"}],"replicas":[{"replica":"http://127.0.0.1:8001","limits":{"max_num_seqs":16,"max_in_flight":64},"hello":{"type":"hello","t":38.166,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796130076605,"limits":{"max_num_seqs":16,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}},{"replica":"http://127.0.0.1:8002","limits":{"max_num_seqs":16,"max_in_flight":64},"hello":{"type":"hello","t":38.563,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796130076605,"limits":{"max_num_seqs":16,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}}]}
```

### Tool result

```json
{"result":[{"replica":"http://127.0.0.1:8001","alive":true,"in_flight":1,"waiting":0,"running":1,"kv":{"num_blocks":2560,"block_size":16,"free":2555,"in_use":5,"cached":0,"empty_slots":9,"evictions":0}},{"replica":"http://127.0.0.1:8002","alive":true,"in_flight":0,"waiting":0,"running":0,"kv":{"num_blocks":2560,"block_size":16,"free":2560,"in_use":0,"cached":0,"empty_slots":0,"evictions":0}}]}
```

### Tool call: `mcp__ullm__requests`

```json
{}
```

### Tool result

```json
{"following":true,"active":[{"rid":"r1-3","replica":"http://127.0.0.1:8001","state":"running","prompt_tokens":11,"max_tokens":200,"age_ms":229.20499999999993}],"recent":[{"rid":"r1-2","replica":"http://127.0.0.1:8001","reason":"length","prompt_tokens":11,"completion_tokens":200,"cached_tokens":0,"ttft_ms":2.77,"e2e_ms":315.443}]}
```

### Tool call: `mcp__ullm__bench_summary`

```json
{}
```

### Tool result

```json
{"path":"m6/d","started":"2026-12-01T08:31:19+00:00","commit":"d209ec2534950cc80daa6f7564c1a3e4d8fa9253","summary":"# VALID: m6-d, concurrency 8\n\n- Baseline `ullm-cache-off` and its twin; engines `ullm-cache-on`. One server per chunk.\n- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 600 s; seed 0.\n- Commit `d209ec253495`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 24%, Low Power Mode False. Over 10 probes: charging in 4, lid open in 10.\n\n## Gates\n\n- **Conditions**: passed. 9470 clock samples, 10 probes on AC.\n- **Liveness**: passed. 3 of 3 blocks, ended completed; 0 of 270 requests failed; 0 prompt lengths differ.\n- **Memory**: passed. peak GB of limit: ullm-cache-off 8.7/12.5, ullm-cache-off-twin 8.8/12.5, ullm-cache-on 8.9/12.5; swap never grew.\n- **Twin**: passed. Peak 1.0003 (limit 0.005).\n\n## Regimes\n\nPeak 3, Sustained 0, Transition 0 blocks. Transition blocks are in raw.jsonl and in no table.\n\n## Peak\n\nRatio to `ullm-cache-off`: median [95% block-bootstrap interval], prompts/blocks. Below 1 is faster for TTFT, TPOT and E2E; above 1 is faster for output tok/s.\n\n| Engine | TTFT | TPOT | E2E | Output tok/s |\n|---|---|---|---|---|\n| ullm-cache-on | 0.250 [0.249, 0.262], 48/3 | 1.008 [1.005, 1.017], 45/3 | 0.432 [0.412, 0.435], 66/3 | 1.007 [1.003, 1.007], 3/3 |\n| ullm-cache-off-twin | 1.001 [1.000, 1.002], 48/3 | 1.000 [1.000, 1.000], 45/3 | 1.001 [1.001, 1.002], 66/3 | 1.000 [1.000, 1.000], 3/3 |\n| floor | ±0.002 | ±0.000 | ±0.002 | ±0.000 |\n\nAbsolute, ms: p50, p95, p99 [95% block-bootstrap interval of p99].\n\n| Engine | Requests | TTFT | TPOT | E2E | Clock mix |\n|---|---|---|---|---|---|\n| ullm-cache-off | 66 | 6550.5, 14010.5, 14023.1 [14010.5, 14023.1] | 28.2, 398.8, 399.3 [398.8, 399.3] | 7168.6, 20525.6, 23413.6 [23210.7, 23413.6] | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 1% |\n| ullm-cache-off-twin | 66 | 6606.8, 14021.6, 14034.1 [14021.6, 14034.1] | 28.1, 399.8, 401.4 [399.8, 401.4] | 7186.7, 20544.7, 23289.1 [23193.3, 23289.1] | 1470 MHz 98%, 338 MHz 1%, 1338 MHz 1% |\n| ullm-cache-on | 66 | 631.8, 7903.7, 7949.7 [7903.7, 7949.7] | 28.5, 310.2, 345.4 [310.2, 345.4] | 3239.3, 10455.3, 15318.3 [14499.8, 15318.3] | 1470 MHz 96%, 338 MHz 3%, 1338 MHz 0% |\n\nStreams: a stall is a gap over 100 ms between chunks. The footprint is the session's peak.\n\n| Engine | Largest gap (ms) | Stream time in stalls | Peak footprint (GB) |\n|---|---|---|---|\n| ullm-cache-off | 7157 | 45.95% | 8.67 |\n| ullm-cache-off-twin | 7161 | 46.12% | 8.83 |\n| ullm-cache-on | 5328 | 31.41% | 8.94 |\n"}
```

### Tool call: `mcp__ullm__set_limits`

```json
{
  "replica": "http://127.0.0.1:8002",
  "max_num_seqs": 4
}
```

### Tool result

```json
{"max_num_seqs":4,"max_in_flight":64}
```

### Tool call: `mcp__ullm__config`

```json
{}
```

### Tool result

```json
{"url":"http://127.0.0.1:8000","router":[{"replica":"http://127.0.0.1:8001","healthy":true,"in_flight":0,"breaker":"closed"},{"replica":"http://127.0.0.1:8002","healthy":true,"in_flight":0,"breaker":"closed"}],"replicas":[{"replica":"http://127.0.0.1:8001","limits":{"max_num_seqs":16,"max_in_flight":64},"hello":{"type":"hello","t":38.166,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796130076605,"limits":{"max_num_seqs":16,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}},{"replica":"http://127.0.0.1:8002","limits":{"max_num_seqs":4,"max_in_flight":64},"hello":{"type":"hello","t":38.563,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796130076605,"limits":{"max_num_seqs":16,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}}]}
```

## Claude

**1. Replicas and admission limits**

The router at `http://127.0.0.1:8000` has two replicas. Both are healthy and their circuit breakers are closed.

| Replica | max_num_seqs | max_in_flight | Model | KV size |
|---|---|---|---|---|
| `http://127.0.0.1:8001` | 16 | 64 | `fake` v0.0.0 | 2560 blocks × 16 = 40,960 tokens |
| `http://127.0.0.1:8002` | 16 | 64 | `fake` v0.0.0 | 2560 blocks × 16 = 40,960 tokens |

Both replicas also have max_prefill_tokens 4096 and max_model_len 4096.

One thing looks wrong: both replicas identify themselves as `r1` with the same start time (`epoch_unix_ms`). Either they were started with the same replica ID, or 8002 is passing along 8001's details.

**2. KV pools and requests**

- **8001:** 5 of 2560 blocks in use (about 0.2%), 2555 free, 0 cached, 0 evictions. 1 request running, 0 waiting.
- **8002:** 0 of 2560 blocks in use, all free, 0 cached, 0 evictions. Nothing running or waiting.
- **Active:** `r1-3` on 8001 is running, with an 11-token prompt and max_tokens 200. It was 229 ms old.
- **Ended recently:** `r1-2` on 8001 stopped because it reached its length limit (11 prompt tokens + 200 completion tokens, 0 cached). TTFT was 2.8 ms and end-to-end time was 315 ms.

This list only covers requests that arrived while the tools were connected.

**3. Latest committed benchmark (`m6/d`, started 2026-12-01 08:31 UTC, commit `d209ec2`)**

This run is valid: it compared `ullm-cache-on` against a cache-off baseline and an identical cache-off "twin" at concurrency 8 on an Apple M4, and passed all checks (conditions, liveness with 0 of 270 requests failed, memory, and twin agreement within 0.0003). With the cache on, median time to first token dropped to about 0.25× the baseline (632 ms vs 6551 ms at p50) and end-to-end time to about 0.43×, while time per output token and throughput stayed about the same.

**4. Change max_num_seqs on the second replica**

I set `http://127.0.0.1:8002` to `max_num_seqs` 4. Running `config` again confirms its limits are now `{"max_num_seqs": 4, "max_in_flight": 64}`, and 8001 is still at 16. The startup record (`hello`) for 8002 still says 16 because it was recorded when the replica started; the setting in effect is the 4.

## Session

- num_turns: 7
- duration_ms: 13690
- is_error: False
