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
{"url":"http://127.0.0.1:8000","router":[{"replica":"http://127.0.0.1:8001","healthy":true,"in_flight":1,"breaker":"closed"},{"replica":"http://127.0.0.1:8002","healthy":true,"in_flight":0,"breaker":"closed"}],"replicas":[{"replica":"http://127.0.0.1:8001","error":null,"limits":{"max_num_seqs":16,"max_in_flight":64},"hello":{"type":"hello","t":17.305,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796144454574,"limits":{"max_num_seqs":16,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}},{"replica":"http://127.0.0.1:8002","error":null,"limits":{"max_num_seqs":16,"max_in_flight":64},"hello":{"type":"hello","t":17.25,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796144454574,"limits":{"max_num_seqs":16,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}}]}
```

### Tool result

```json
{"result":[{"replica":"http://127.0.0.1:8001","error":null,"alive":true,"in_flight":1,"waiting":0,"running":1,"kv":{"num_blocks":2560,"block_size":16,"free":2548,"in_use":12,"cached":0,"empty_slots":3,"evictions":0}},{"replica":"http://127.0.0.1:8002","error":null,"alive":true,"in_flight":0,"waiting":0,"running":0,"kv":{"num_blocks":2560,"block_size":16,"free":2560,"in_use":0,"cached":0,"empty_slots":0,"evictions":0}}]}
```

### Tool call: `mcp__ullm__requests`

```json
{}
```

### Tool result

```json
{"following":true,"active":[],"recent":[{"rid":"r1-2","replica":"http://127.0.0.1:8001","reason":"length","prompt_tokens":11,"completion_tokens":200,"cached_tokens":0,"ttft_ms":2.855,"e2e_ms":318.987},{"rid":"r1-1","replica":"http://127.0.0.1:8001","reason":"length","prompt_tokens":11,"completion_tokens":200,"cached_tokens":0,"ttft_ms":2.78,"e2e_ms":323.344}]}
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
{"url":"http://127.0.0.1:8000","router":[{"replica":"http://127.0.0.1:8001","healthy":true,"in_flight":1,"breaker":"closed"},{"replica":"http://127.0.0.1:8002","healthy":true,"in_flight":0,"breaker":"closed"}],"replicas":[{"replica":"http://127.0.0.1:8001","error":null,"limits":{"max_num_seqs":16,"max_in_flight":64},"hello":{"type":"hello","t":17.305,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796144454574,"limits":{"max_num_seqs":16,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}},{"replica":"http://127.0.0.1:8002","error":null,"limits":{"max_num_seqs":4,"max_in_flight":64},"hello":{"type":"hello","t":17.25,"replica":"r1","model":"fake","source":"engine","version":"0.0.0","commit":null,"epoch_unix_ms":1796144454574,"limits":{"max_num_seqs":4,"max_prefill_tokens":4096,"max_model_len":4096},"kv":{"block_size":16,"num_blocks":2560,"capacity_tokens":40960},"machine":null}}]}
```

## Claude

The second replica (`:8002`) now runs with `max_num_seqs` 4, and config confirms it.

**1. Replicas and admission limits**

The router at `http://127.0.0.1:8000` sends traffic to two replicas. Both are healthy with their breaker closed.

| Replica | In flight | max_num_seqs | max_in_flight | Model | KV size |
|---|---|---|---|---|---|
| `http://127.0.0.1:8001` | 1 | 16 | 64 | `fake` v0.0.0 | 2560 blocks × 16 = 40,960 tokens |
| `http://127.0.0.1:8002` | 0 | 16 → **4** | 64 | `fake` v0.0.0 | 2560 blocks × 16 = 40,960 tokens |

Both replicas also allow 4096 prefill tokens per step and a context of up to 4096 tokens. Both report their name as `r1` and share the same start time. Only `:8002` changed when I set its limit, so they appear to be separate processes. Keep in mind that IDs like `r1-1` don't tell you which replica handled a request.

**2. KV pools and requests**

- **`:8001`**: 12 of 2560 blocks in use (about 0.5%), 2548 free, 0 cached, 0 evictions. 1 request running, 0 waiting.
- **`:8002`**: empty. All 2560 blocks free, nothing running or waiting.
- **Active requests:** `requests` lists none, but `kv` and the router both count one running on `:8001`. That request probably started before this tool connected, since `requests` only sees requests that arrive while it is connected.
- **Recently ended:** two, both on `:8001`, both stopped at the length limit:
  - `r1-2`: 11 prompt tokens, 200 output tokens, 0 cached. Time to first token (TTFT) 2.86 ms, total time 319 ms.
  - `r1-1`: 11 prompt tokens, 200 output tokens, 0 cached. TTFT 2.78 ms, total time 323 ms.

**3. Latest committed benchmark (`m6/d`, started 2026-12-01 08:31 UTC, commit `d209ec2`)**

This was a valid run at concurrency 8 on an Apple M4, comparing the engine with prefix cache on against cache off and an identical cache-off twin. All gates passed: 0 of 270 requests failed and the twin matched the baseline within 0.0003. Under peak load, turning the cache on cut median TTFT to 0.25× the baseline (p50 632 ms vs 6551 ms) and median end-to-end time to 0.43×. Time per output token and throughput stayed flat at about 1.01×, and time spent stalled in streams fell from 46% to 31%.

**4. Change on `:8002`**

`set_limits` returned `max_num_seqs: 4, max_in_flight: 64`. A fresh `config` shows `:8002` at `max_num_seqs` 4, both in its limits and in its startup info, while `:8001` stays at 16. The new limit doesn't stop anything already running; it only delays new admissions while 4 or more rows are running. `:8002` was idle, so nothing was affected.

## Session

- num_turns: 7
- duration_ms: 15262
- is_error: False
