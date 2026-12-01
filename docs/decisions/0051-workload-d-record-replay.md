# 0051: Router record mode and workload D replay

**Status:** accepted · **Task:** M6-T4 (R7, B2) · **Follows:** DEC-12, 0016, 0042, 0045

## Context

- R7: an opt-in router flag writes request bodies and arrival offsets to a trace file for workload D. Local only; the file holds prompt text. B2: workload D is recorded multi-turn agent sessions, replayed verbatim; it measures per-turn prefix hit rate and TTFT. DEC-12: Qwen3-0.6B cannot drive a coding agent, so the sessions come from elsewhere.
- The author decided (this task): the sessions come from an open-source agent, opencode, run on this repo through the router, with Qwen3-8B 4-bit as the only replica. The trace is committed after the author reads it. The replay sends each request at its recorded offset, open loop.
- The first capture used `mlx_lm.server` 0.32.2 as the replica. It sends no headers while it prefills (`server.py` `handle_completion`: headers after `generate` returns), and opencode's first request is about 8,000 tokens with a title request beside it. The router's 30 s first-byte timeout (0045) cut them, the breaker opened, and every later request got `no_replica`: 30 recorded, 6 reached the replica. `ullm serve --model qwen3-8b-4bit` sends headers at once and keepalives every 10 s (0045 item 15); on the same recorded request it answered with two tool calls in 76 s. The author chose it over a router timeout flag.
- `internal/proxy` reads each body whole (at most `MaxBody`, 8 MiB) before the first attempt (0045). The router binds 127.0.0.1 and refuses other `Host` names.
- Claims come from sessions (0016): engines take turns on the same prompts, with a baseline twin as the noise floor. Workload C already runs the whole workload in file order per block (`InOrder`, 0042). `loadgen.send` builds a body from `WorkloadRequest.messages`, whose `Message` is `system`, `user` or `assistant` with string content: an agent's `tools`, `tool` messages and assistant `tool_calls` do not fit it.
- `ullm serve` accepts what an agent sends (0044): text content parts, `developer`, assistant `tool_calls`, `tool` messages, `tools`, `tool_choice`. It returns `usage.prompt_tokens_details.cached_tokens`. The bench reads only `prompt_tokens` and `completion_tokens`.

## Decision

1. **Record.** `ullm-router --record <path>` creates `<path>` with `O_EXCL` and mode 0600; an existing file refuses the start (exit 2). Each `POST /v1/chat/completions` body that is valid JSON is written, before routing, as one line: `{"offset_ms": <ms since the router started>, "body": <the body, compacted>}`. A body that is not JSON is logged and skipped: the engine refuses it anyway. The proxy gets the recorder as `proxy.New(..., record func(arrival time.Time, body []byte))`, nil when off. The recorder in `internal/record` writes each line with one `Write` under a mutex. On the first write error it stops, logs, and makes the router exit 1 at shutdown, so a capture never ends green with a hole in it. Start and shutdown print a line to stderr: the path, that it holds prompt text, and the count.
2. **Capture.** `scripts/capture_workload_d.sh` starts `ullm serve --model qwen3-8b-4bit` (pinned in `ullm.models`) on 8001, the router with `--record` on 8000, then four `opencode run` tasks in two lanes of two, the second lane 30 s behind the first, so sessions overlap without two 8B prompts queued per lane. Each task works in its own `git archive` copy of a fixed commit under `/tmp/ullm-workload-d/`, so no body carries the author's home path. opencode runs with `HOME` and its XDG directories under `/tmp/ullm-workload-d/`, so it reads none of the author's agent instructions. Its bash tool may only run `ls`, `cat` and `grep`, and it may edit the copies. `cat` and `grep` take absolute paths, and opencode treats path checks for bash as advisory, so the author reads the trace before it is committed. The committed trace was captured with `rg` and `git diff` allowed too. They were removed afterwards because `rg --pre` runs a program and `git diff --output` writes any file. The recorded agent made no bash call: its tool calls are `read`, `glob`, `grep`, `edit` and `task`. The opencode version (1.19.6, installed under `/tmp/ullm-workload-d/tool`), the model revision, the commit and the four task prompts are in the script and go into the workload's `capture`. A task that fails fails the script.
3. **Convert.** `bench/make_workload_d.py <trace> --out bench/workloads/d.json` writes a `TraceWorkload`:
   - each `TraceRequest` keeps the prompt fields verbatim (`messages`, `tools`, `tool_choice`), plus `id`, `offset_s` (from the first request), `session`, `turn`, `max_tokens` and `prompt_tokens`.
   - It drops the fields every target gets anew (`model`, `stream`, `stream_options`, `temperature`, `top_p`, `max_tokens`, `max_completion_tokens`, `chat_template_kwargs`) and refuses any other field, so nothing that shapes the prompt is lost unseen.
   - It validates each body with the server's `ChatCompletionRequest` and counts `prompt_tokens` with the server's render path (`m.template()`, `template_tools`), so the session's prompt-mismatch gate holds.
   - A request continues the session whose last request's messages are a prefix of its own; otherwise it starts a session. `turn` counts from 1.
   - It refuses a body that contains the user's home path or user name, and a line it cannot parse, naming the line.
   - `max_tokens` is 256 for every turn (the author's call).
4. **Schema.** `bench/schema.py` adds `TraceRequest`, `TraceWorkload` (`kind: "trace"`), and `load_any(path) -> Workload | TraceWorkload`. `WorkloadRequest` and `TraceRequest` each give `prompt_fields() -> dict[str, JsonValue]`; `loadgen.send` builds the body from it, and the common fields stay the loadgen's (rule 7). `Usage` adds `cached_tokens: int | None`, read from `prompt_tokens_details`; older runs read as `None`.
5. **Replay.** `Group` adds `pace: "closed" | "recorded"`, default `closed`. A `recorded` group needs `in_order`: each block is the whole trace, sent by `loadgen.recorded_loop` at each request's `offset_s`, however many are open. The warm-up stays closed loop at `concurrency`. `bench/groups/m6-d.json`: `ullm-cache-off` is the baseline, `ullm-cache-on` the engine, both `ullm serve` direct (no router), Qwen3-0.6B bf16, thinking off.
6. **Report.** `bench/turns.py` reads a session directory and its trace workload and writes `turns.md`: per regime, engine and turn bucket (1, 2-4, 5-9, 10-19, 20+, all), the requests, the mean prompt tokens, the share of prompt tokens served from the cache, and TTFT p50 and p99. TTFT stays the bench's: the first text chunk. `ullm serve` holds a tool call back until it closes (0044), so a reply that opens with one shows the client no first token: it is counted, not timed. One at a time, prefix caching does not change greedy output (Q3). Batched, a near-tie can differ (0021), so the engines may time slightly different replies: `turns.md` gives each row's timed count. The README gets a workload D section from it, and `docs/CLAIMS.md` a row.

## Consequences

- Verbatim replay sends Qwen3-8B's recorded replies as the history, not what Qwen3-0.6B generated. A turn's cache can hold only the previous turn's prompt, not the previous reply. The hit rate is a lower bound on what a live agent gets; every result states this.
- The offsets include Qwen3-8B's think and generation time. Qwen3-0.6B answers faster, so the replay has idle gaps and runs as long as the capture.
- The trace is the author's to publish: the converter's checks do not replace the read.
- Tests that build the router carry the `router` marker: `ci-core` has no Go, so `ci-router` runs them (0007).

## Alternatives

- A one-off replay command outside sessions: no twin, no B5 conditions, so no claim (0016).
- The router replays its own trace in Go: the bench, its timing and its gates are Python.
- Replay waits for each turn's reply before the next (the author chose recorded offsets).
- Model the agent's messages in the bench `Message` type: the bench would copy the server's schema. The server's own model validates them once, in the converter.
