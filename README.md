# uLLM

![The hosted replay of a real run: workload B, a shared 3,000-token system prompt, at concurrency 8 on an M4, labelled REPLAY](docs/assets/demo.gif)

**[Open the hosted replay](https://kabir-fx.github.io/uLLM/)**: a recorded run of the real engine, in your browser, no install ([claims 27, 36](docs/CLAIMS.md)).

uLLM is a small, readable LLM inference engine for Apple Silicon, written from scratch on [MLX](https://github.com/ml-explore/mlx), with continuous batching, an OpenAI-compatible streaming API and a real-time terminal that shows every scheduling decision. It is a proof-of-work project, not a product: [mlx-lm](https://github.com/ml-explore/mlx-lm) is its correctness reference and its benchmark baseline, and every claim below has a row in the [claims ledger](docs/CLAIMS.md) with a command that reproduces it.

## What works today

- **Engine** (Python, MLX): its own generation loop, sampler, streaming detokenizer and stop check; continuous batching over a contiguous batch KV cache with first-come-first-served admission by row and KV-slot limits. Greedy output at batch size 1 gives exactly mlx-lm's token IDs for every golden prompt; at batch sizes 2, 4 and 8 every token is in mlx-lm's top 2 and within 0.25 logprob of its best ([claims 9, 12, 23](docs/CLAIMS.md)).
- **API server**: OpenAI-compatible `/v1/chat/completions`, streamed or not, tested with the official OpenAI Python SDK, 50 concurrent clients and client disconnects ([claims 14 to 16](docs/CLAIMS.md)).
- **Telemetry**: every engine step goes onto a bounded bus that never blocks the engine thread, out to a live stream, a recorder and Prometheus `/metrics`; telemetry on costs no throughput the benchmark can see ([claims 25, 26, 38](docs/CLAIMS.md)).
- **Terminal** (TypeScript, React, Canvas 2D): step chart, batch strip, KV block grid, requests table, load launcher and playground in live mode; replay of recorded runs, also as the hosted build; 60 fps under a stress trace ([claims 27 to 29, 39, 51, 52](docs/CLAIMS.md)).
- **Benchmarks**: paired sessions against `mlx_lm.server` under checked run conditions, with bootstrap intervals and a twin of the baseline as the noise floor ([claims 17 to 20](docs/CLAIMS.md)).
- **MCP server**: `ullm mcp` lets a coding agent read metrics, requests, KV, configuration and the latest benchmark, and set a replica's admission limits ([claim 66](docs/CLAIMS.md)).
- **Grafana**: `make grafana` runs pinned Prometheus and Grafana on 127.0.0.1 with one dashboard ([claim 37](docs/CLAIMS.md)).
- **Tracing**: with `--otlp-endpoint`, the router and `ullm serve` send OpenTelemetry spans, and each request is one trace from `router.request` to `engine.decode`; `make grafana` also runs Jaeger on 127.0.0.1:16686 ([claim 65](docs/CLAIMS.md)).

## Architecture

```mermaid
flowchart LR
    client["Clients<br/>curl, OpenAI SDK, bench.loadgen"]
    subgraph serve["ullm serve (one process, 127.0.0.1:8000)"]
        api["API server<br/>FastAPI, SSE"]
        bridge["EngineClient<br/>request queue, one output queue per request"]
        subgraph thread["Engine thread: the only thread that touches MLX"]
            sched["Scheduler<br/>FCFS, row and KV-slot limits"]
            runner["MLXRunner<br/>prefill, batched decode, BatchKV"]
            stop["Sampler, stop check,<br/>streaming detokenizer"]
        end
        bus["Telemetry bus<br/>bounded, never blocks"]
        hub["Hub<br/>event loop"]
    end
    terminal["Terminal<br/>live or replay"]
    prom["Prometheus and Grafana<br/>Docker"]
    rec[("recording<br/>.jsonl.gz")]

    client <-->|HTTP and SSE| api
    api <--> bridge
    bridge <--> sched
    sched --> runner --> stop
    thread --> bus --> hub
    hub -->|/telemetry/stream| terminal
    hub --> rec
    hub -->|/metrics| prom
    rec -->|replay| terminal
```

The Go router and preemption are not built yet; see [Limitations](#limitations).

## Benchmarks

Workload A (distinct chat dialogues, Qwen3-0.6B in bf16), closed loop, against batched `mlx_lm.server` without prompt cache. Each ratio is paired prompt by prompt within a block, so both engines saw the same prompts under the same GPU state. This table is generated from the committed sessions in [`bench/results/m2/sweep/`](bench/results/m2/sweep/) by `make readme`, and CI fails if it drifts from them ([claim 34](docs/CLAIMS.md)).

<!-- bench.readme: generated from bench/results/m2/sweep by `make readme` -->
| uLLM ÷ `mlx-lm-batched-no-cache`, Sustained | c1 | c2 | c4 | c8 |
|---|---|---|---|---|
| Output tok/s | 1.006 [0.994, 1.020] | 1.079 [1.053, 1.099] | 1.093 [1.050, 1.117] | 1.120 [1.086, 1.170] |
| TTFT | 0.841 [0.793, 0.863] | 0.548 [0.505, 0.586] | 0.465 [0.424, 0.526] | 0.424 [0.375, 0.482] |
| TPOT | 1.014 [1.008, 1.024] | 1.003 [0.995, 1.027], within noise | 1.044 [1.018, 1.080] | 1.008 [0.964, 1.038], within noise |
| E2E | 0.989 [0.981, 0.999] | 0.919 [0.900, 0.938] | 0.912 [0.887, 0.930] | 0.891 [0.844, 0.921] |
| Prompts / blocks | 204 / 17 | 240 / 20 | 228 / 19 | 216 / 9 |

Median [95% block-bootstrap interval]; below 1 is faster for TTFT, TPOT and E2E, above 1 for output tok/s. `mlx-community/Qwen3-0.6B-bf16`, workload A, closed loop. Apple M4, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2; commit `c51200e`, dirty tree. Every session VALID under the run conditions (decision 0016).
<!-- bench.readme: end -->

Why each gap exists, from uLLM's own step recordings and mlx-lm's source, is in [the sweep's README](bench/results/m2/sweep/README.md). In short:

- **TTFT is lower, more so with concurrency.** uLLM prefills a waiting prompt at its next step. `mlx_lm.server` takes a new request only after a 0.5 s budget of batch steps (read in its source, not measured). The gap at concurrency 1 has no measured cause ([claim 30](docs/CLAIMS.md)).
- **That costs some TPOT.** uLLM prefills one prompt per step, so running requests pause for other requests' prefill: 0.101, 0.218 and 0.311 of a decode span at concurrency 2, 4 and 8 ([claim 31](docs/CLAIMS.md)).
- **Concurrency 16 has no ratio.** The baseline held 11.5 GiB and the Mac swapped, so both sessions were discarded ([claim 33](docs/CLAIMS.md)).

### Agent sessions: workload D

`ullm-router --record <file>` writes each chat request it receives, with its arrival time, to a trace (decision 0051). Workload D is four opencode 1.19.6 coding tasks recorded that way, with Qwen3-8B 4-bit behind `ullm serve`: 22 requests in 9 sessions, carrying tool schemas, tool calls and a history that grows each turn, with prompts of 561 to 15,370 tokens. `make bench-d` replays it at the recorded times against `ullm serve` on Qwen3-0.6B bf16, with the prefix cache on and off ([claim 64](docs/CLAIMS.md)).

| Turns | Requests | Prompt tokens, mean | From the cache | TTFT p50, cache off → on (ms) | TTFT p99, cache off → on (ms) |
|---|---|---|---|---|---|
| 1 | 27 | 4,623 | 32.1% | 274 → 106 | 6,861 → 6,125 |
| 2-4 | 33 | 11,474 | 82.4% | 10,151 → 897 | 14,023 → 7,950 |
| 5-9 | 6 | 9,668 | 97.8% | 6,551 → 333 | 6,989 → 632 |
| all | 66 | 8,507 | 72.8% | 6,551 → 632 | 14,023 → 7,950 |

Paired by prompt, cache on ÷ off: TTFT 0.250 [0.249, 0.262], E2E 0.432 [0.412, 0.435], TPOT 1.008 [1.005, 1.017]; the twin is within 0.002 of the baseline. Turn 1 already reads from the cache because the sessions share opencode's system prompt and tool schemas. The history holds the 8B model's replies, so a turn can reuse the turn before's prompt but not its reply: the share from the cache is a lower bound on a live agent's. TTFT is the first text chunk, so the 18 replies that open with a tool call are counted but not timed. Three Peak blocks at the recorded times, at most 2 requests in flight (the group's concurrency 8 sets only the warm-up, so `summary.md`'s header says 8), 256 output tokens a turn, from [`bench/results/m6/d/`](bench/results/m6/d/) (`turns.md`, `summary.md`). Apple M4, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2; commit `d209ec2`; a VALID session (decision 0016).

### Routing: workload B

`ullm-router --policy prefix|round-robin` in front of two `ullm serve` replicas, each with the prefix cache on, `--max-model-len 8192` and a 2.1875 GiB KV pool. Round-robin is the baseline, prefix-aware routing the engine, at concurrency 4. Both replicas share one GPU, so this measures routing, not throughput (decision 0054).

| Workload | Session | From the cache: round-robin, twin → prefix | TTFT, prefix ÷ round-robin | TTFT p50, round-robin → prefix (ms) |
|---|---|---|---|---|
| B, one system prompt | VALID | 99.2%, 99.2% → 99.2% | 0.764 [0.731, 0.809] | 281.0 → 215.5 |
| B over 8 system prompts | DISCARDED | 45.3%, 43.1% → 70.3% | not claimed | not claimed |

With one shared prompt, prefix-aware routing sends all of a chunk's requests to the replica that holds it: it leaves that replica only when it has 4 more open requests than the other (`PrefixSlack`, decision 0048), which concurrency 4 never reaches. Round-robin's warm-up leaves the prompt on both replicas. So the cache share is 99.2% under both, and the TTFT ratio compares one replica running 4 requests against the same 4 split between two replicas that share the GPU; prefix-aware routing's TTFT p50 is lower and its p99 higher (491.7 against 429.9 ms) ([claim 67](docs/CLAIMS.md)). With 8 prompts, round-robin sends each prompt to both replicas, so each replica's pool sees all 8. That session swapped (the round-robin stack peaked at 10.8 GB) and failed the twin gate, so only its cache shares are claimed ([claim 68](docs/CLAIMS.md)). Each chunk starts both replicas cold. From [`bench/results/m5/`](bench/results/m5/) (`routing.md`, `summary.md`). Apple M4, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2; commit `a06fde8`.

## Quantization

Qwen3-0.6B in bf16, 8-bit and 4-bit (the pre-quantized mlx-community weights), each scored by `make evals-quant` on the same machine and commit. This table is generated from the committed runs in [`evals/results/m6/`](evals/results/m6/) by `make readme`, and CI fails if it drifts from them ([claim 61](docs/CLAIMS.md)).

<!-- evals.table: generated from evals/results/m6/t2-* by `make readme` -->
| Qwen3-0.6B | bf16 | 8-bit | 4-bit |
|---|---|---|---|
| WikiText-2 perplexity | 23.12 ± 0.14 | 23.19 ± 0.14 | 27.17 ± 0.17 |
| GSM8K exact match, 200 items | 64.5% ± 3.4 | 65.5% ± 3.4 | 46.5% ± 3.5 |
| No answer / cut off at 512 tokens | 6 / 7 | 7 / 8 | 20 / 19 |
| BFCL tool calls valid, 600 items | 94.0% ± 1.0 | 94.3% ± 0.9 | 71.7% ± 1.8 |
| No call / malformed / off the schema | 31 / 2 / 3 | 29 / 2 / 3 | 164 / 4 / 2 |
| Output tok/s, one request at a time | 61.0 | 108.0 | 150.7 |
| Server peak footprint | 3.51 GiB | 2.99 GiB | 2.78 GiB |

Perplexity ± its standard error (delta method, as mlx-lm's `eval_ppl`), over 298,716 tokens in 1,024-token windows. Exact match and tool-call validity ± their binomial standard error in points. Greedy, thinking off, one GSM8K prompt (decision 0036). A tool-call reply is valid when every call matches its tool's JSON Schema, BFCL `simple_python` and `multiple` (decision 0047). Output tok/s and the footprint come from the GSM8K run itself: through `ullm serve --max-num-seqs 1`, HTTP and prefill included. They are not a benchmark under B5. The footprint includes the KV blocks the prefix cache, on by default, holds after the 200 GSM8K prompts (decision 0047). Apple M4, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2; commit `81379bf`; on AC power, Low Power Mode off (decision 0040).
<!-- evals.table: end -->

## Structured output

`response_format` with `json_object` or a JSON schema, `tool_choice: "required"` and a named tool are enforced while the model samples: llguidance turns the schema into a token mask for each step, and the sampler removes every token the mask forbids (decision 0049). The table is generated from the committed runs in [`evals/results/m6/`](evals/results/m6/) and [`bench/results/m6/t3-throughput`](bench/results/m6/t3-throughput/) by `make readme` ([claim 62](docs/CLAIMS.md)).

<!-- evals.table structured: generated from evals/results/m6/t3-* and bench/results/m6/t3-throughput by `make readme` -->
| Qwen3-0.6B | bf16 | 8-bit | 4-bit |
|---|---|---|---|
| JSONSchemaBench valid, 200 schemas, constrained | 85.5% ± 2.5 | 85.5% ± 2.5 | 82.5% ± 2.7 |
| Refused / cut off / invalid, constrained | 20 / 9 / 0 | 20 / 9 / 0 | 20 / 15 / 0 |
| The same schemas, free (`text`) | 0.0% ± 0.0 | 0.0% ± 0.0 | 0.0% ± 0.0 |
| Free: not JSON (of them, valid inside a ```json fence) / cut off | 181 (138) / 19 | 181 (134) / 19 | 181 (130) / 19 |
| BFCL valid, `tool_choice: required`, 600 items | 99.8% ± 0.2 | 99.8% ± 0.2 | 99.8% ± 0.2 |

Validity is the share of all 200 schemas whose reply parses and passes the schema's own JSON Schema draft, ± its binomial standard error in points; a schema the server refuses (llguidance cannot compile it) counts as not valid. The first 100 test schemas of JSONSchemaBench's Glaiveai2K and Github_medium, the benchmark's own instruction with no worked examples, greedy, thinking off, 512 tokens at most, one request at a time (decision 0049). A fenced reply does not count as valid: a client parsing it as JSON fails. Cost of the constraint, bf16, the same schemas from 8 clients to `--max-num-seqs 8`: output 179.1 tok/s constrained, 173.8 free; TPOT p50 32.5 and 42.8 ms, p99 86.8 and 64.3 ms (the free replies are a different length and content, so this is not a paired comparison). Apple M4, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2; commit `df3e258`; on AC power, Low Power Mode off (decision 0040).
<!-- evals.table structured: end -->

Measured on its own, paired on the same 8 sequences, a fully masked 8-row decode step takes 24.24 ms at p50 against 23.41 ms without masks, and the engine thread spends 29 µs per constrained token at p50 (242 µs at p99) advancing the grammar ([claim 63](docs/CLAIMS.md)).

## MCP server

`ullm mcp` is a Model Context Protocol server on stdio over the router or one `ullm serve`, on this machine only (decision 0053). Its tools: `metrics`, `requests`, `kv`, `config`, `bench_summary`, and `set_limits`, which changes one replica's `max_num_seqs` or `max_in_flight` while it runs. A lower limit stops no running request. To add it to Claude Code:

```sh
claude mcp add ullm -- uv run --project /path/to/uLLM ullm mcp --url http://127.0.0.1:8000
```

[`docs/mcp-session/transcript.md`](docs/mcp-session/transcript.md) is a recorded session in which Claude Code uses it ([claim 66](docs/CLAIMS.md)).

## Verify it yourself

On any Apple Silicon Mac with [uv](https://docs.astral.sh/uv/), Go 1.25, Node 24 and pnpm:

```sh
make verify
```

It downloads Qwen3-0.6B at its pinned revision (about 1.2 GB), then runs:

| Step | Claims |
|---|---|
| The equivalence suite at full length, 128 tokens: mlx-lm against the goldens, then uLLM's runner, engine (batch sizes 1, 2, 4, 8) and HTTP server against mlx-lm on your machine | 8, 9, 12, 14, 23 |
| The property tests: scheduler, batch KV, detokenizer, stop check, telemetry round trip | 10, 24 |
| `ullm sim`: the real engine on a fake model with 50 clients, its trace checked | 13 |
| A benchmark smoke run against `ullm serve` on the model; its run directory holds `metrics.txt` and `raw.jsonl` to compare | 26 |

On a chip other than the one that made the goldens, bf16 arithmetic can flip a near-tied greedy token; the golden check reports that as a warning, and a flip at a confident position fails. uLLM is always compared against mlx-lm run on the same machine.

Other checks: `make check` (lint, types, unit and property tests; no model), `make ci` (every CI job), `make bench-sweep` (the table above, on an idle 16 GB Mac on AC power).

## Quickstart

```sh
make models                      # Qwen3-0.6B, pinned
uv run ullm serve                # 127.0.0.1:8000; --fake runs without a model
```

```sh
curl -N http://127.0.0.1:8000/v1/chat/completions -H 'content-type: application/json' \
  -d '{"model": "mlx-community/Qwen3-0.6B-bf16", "stream": true,
       "messages": [{"role": "user", "content": "Explain the KV cache in one sentence."}]}'
```

Watch it live in the terminal:

```sh
uv run python -m bench.control --target http://127.0.0.1:8000   # optional: the load launcher
pnpm -C terminal install && pnpm -C terminal dev
# open http://127.0.0.1:5173/?live=http://127.0.0.1:8000/telemetry/stream
```

## A guided tour of the code

Start with the engine thread and follow one request.

| File | What to read it for |
|---|---|
| [`src/ullm/core/engine.py`](src/ullm/core/engine.py) | The engine loop: take new requests, schedule, run one step on the runner, emit outputs and telemetry. One thread owns all of it, and `core` never imports MLX (claim 1) |
| [`src/ullm/core/scheduler.py`](src/ullm/core/scheduler.py) | Continuous batching: who prefills and who decodes this step, FCFS, admission by rows and padded KV slots |
| [`src/ullm/core/request.py`](src/ullm/core/request.py) | The request state machine |
| [`src/ullm/core/client.py`](src/ullm/core/client.py) | The thread bridge between asyncio and the engine thread: queues only |
| [`src/ullm/runner/mlx_runner.py`](src/ullm/runner/mlx_runner.py) | Prefill and batched decode on the model, without mlx-lm's generation loop (claim 2) |
| [`src/ullm/runner/kv/batch.py`](src/ullm/runner/kv/batch.py) | `BatchKV`: the contiguous batch KV cache, one left-padded row per sequence, repacked whenever the set of rows changes |
| [`src/ullm/runner/sampler.py`](src/ullm/runner/sampler.py), [`src/ullm/core/stop.py`](src/ullm/core/stop.py), [`src/ullm/runner/detokenizer.py`](src/ullm/runner/detokenizer.py) | Sampling with per-request seeds, stop strings, streaming text |
| [`src/ullm/server/app.py`](src/ullm/server/app.py) | The OpenAI-compatible server, SSE, disconnects, `/metrics`, `/telemetry/stream` |
| [`src/ullm/telemetry/bus.py`](src/ullm/telemetry/bus.py) | The bounded bus and hub: how telemetry leaves the engine thread without blocking it |
| [`tests/equivalence/`](tests/equivalence/) | The correctness anchor: uLLM's tokens against mlx-lm's |
| [`bench/session.py`](bench/session.py), [`bench/paired.py`](bench/paired.py) | How a benchmark session is run and how its ratios and intervals are computed |

`core` plus `runner` is 1,698 lines at M2, tests excluded (`find src/ullm/core src/ullm/runner -name '*.py' | xargs wc -l`, [claim 35](docs/CLAIMS.md)). Design choices are recorded in [`docs/decisions/`](docs/decisions/).

## Limitations

- **One model, one machine.** Qwen3-0.6B in bf16, measured on a fanless 16 GB M4 Air. No other model or chip is benchmarked.
- **Batched output is close, not identical.** Above batch size 1 the forward runs at other shapes, and bf16 arithmetic can flip a near-tied token. The test holds each token to mlx-lm's top 2 within 0.25 logprob, not to exact IDs (decision 0021).
- **No preemption yet.** Admission reserves every row's prompt plus `max_tokens`, in padded slots and in KV blocks (decisions 0020 and 0035). So a prefix-cache hit saves prefill work but does not admit a request sooner. Preemption comes in M3-T6.
- **A prefix-cache hit needs the same tokens from the start.** One changed early token, such as a timestamp in a system prompt, gives zero hits: `ullm_prefix_cache_hit_tokens_total` stays flat while similar traffic repeats. Tenants share cached blocks until the cache salt in M3-T7. `ullm serve --prefix-cache off` turns the cache off.
- **A prefix-cache hit can flip a near-tie.** The prefill after a hit runs at another shape, so its tokens are held to mlx-lm started from a prompt cache of the same prefix, not to plain mlx-lm (decision 0037).
- **One prompt per prefill step.** Running requests pause for each new prompt's prefill, which costs them TPOT (claim 31). Chunked or batched prefill is not built.
- **No router yet.** The Go router in `router/` is a stub; prefix-aware routing, retries and a circuit breaker come in M5.
- **No quality evals yet.** M4 adds them.
- **Concurrency 16 is not measured** on this machine, because the baseline does not fit beside macOS (claim 33).

## Repository

| Path | What |
|---|---|
| `src/ullm/` | The engine: `core/` (MLX-free decisions), `runner/` (tensors), `server/`, `telemetry/` |
| `tests/` | `unit/`, `property/`, `equivalence/`, `integration/` |
| `bench/` | Load generator, sessions, analysis; committed results in `bench/results/` |
| `terminal/` | The real-time terminal, its fixture traces and browser tests |
| `deploy/` | Prometheus, Grafana and Jaeger for `make grafana` |
| `router/` | The Go router (stub) |
| `docs/` | The [specification](docs/AGENT_ROADMAP.md), [decisions](docs/decisions/), the [claims ledger](docs/CLAIMS.md), the [AI log](docs/AI_LOG.md) |

`make` lists every target.

## License

[MIT](LICENSE)
