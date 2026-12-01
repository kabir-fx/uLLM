# M6-T5: MCP server

**State:** DONE at `be13ffa`. Read the Result, then type `/ship` in this chat.
**Decision record:** [0052](../decisions/0052-mcp-server.md) (the full design, for agents) · **Spec:** roadmap M6-T5 (A4)

## The goal

A coding agent such as Claude Code can ask a running uLLM about its state. The state is metrics, requests, KV cache, configuration and the latest benchmark. The agent can also change the admission limits of one replica.

## The problem

- No MCP server exists. `src/ullm/mcp/` holds only a docstring.
- No endpoint lists requests. Requests exist only as `req.*` events on `/telemetry/stream`.
- The admission limits come from the frozen `EngineConfig`. Nothing changes them while the engine runs.
- Only the engine thread may touch the scheduler (rule 2). So a change to `max_num_seqs` must travel as a ticket.
- The terminal reads its batch cap from `hello.limits`. A new `hello` clears the terminal, so the engine cannot send one to announce new limits.
- The catalog asks for a policy switch. The engine has one policy, FCFS (decision 0020). You moved the switch to E16.

## How it works

```
Claude Code ──stdio──▶ ullm mcp --url http://127.0.0.1:8000
                          │  /health, /metrics, /telemetry/stream
                          ▼
                       ullm-router ──▶ replicas (ullm serve)
                          ▲                 │  GET and POST /admin/limits
                          └─────────────────┘  ◀── set_limits goes straight to one replica
```

1. `ullm mcp` (`src/ullm/mcp/server.py`): a separate process that Claude Code starts. It speaks MCP over stdio through the `mcp` SDK. It refuses a URL that is not on this machine.
2. Replica list: each call reads `/health` at the URL. A router answers with its replicas. A lone `ullm serve` is the only replica.
3. Follower (`src/ullm/mcp/requests.py`): one task reads `/telemetry/stream` and keeps the active requests and the newest 100 that ended.
4. Six tools: `metrics`, `requests`, `kv`, `config`, `bench_summary` and `set_limits`. Each returns JSON.
5. Admin endpoint (`src/ullm/server/app.py`): `GET` and `POST /admin/limits` on each replica. The POST takes only JSON, and the `Host` check applies.
6. Control path (`src/ullm/core/client.py`, `engine.py`): `max_in_flight` changes on the API thread. `max_num_seqs` goes to the engine thread as a `SetLimits` ticket.
7. `limits` event (C2): the engine sends it after the change. Both hubs replay it to a late reader. The terminal updates its batch cap from it.

The agent read the `mcp` 2.3.0 source in `.venv` for the server and client calls. FastMCP is now `MCPServer`.

## What you get at the end

- Run `make up`, then `uv run ullm mcp --url http://127.0.0.1:8000` from an MCP client. Or add it to Claude Code with `claude mcp add`. The README shows the command.
- A test in the core CI job starts `ullm serve --fake` and `ullm mcp`. It lists the tools and calls each one.
- A router test does the same behind the real router with two replicas. It shows that `set_limits` changes one replica and that its `limits` event arrives.
- Unit tests: the follower folds events correctly and stays bounded. The engine admits up to a new `max_num_seqs` and preempts nobody when it drops. The server refuses bad bodies and other content types. A late reader gets the newest `limits`.
- A recorded session of Claude Code that uses the server, in `docs/mcp-session/`.

What you do not get yet:

- A policy switch. E16 adds it with the policy interface.
- Requests that started before the follower connected. The counts in `/health` stay exact.

## Where this puts the project

```
M5  █ █ █ █ ░ ░
M6  █ █ █ █ ▓
M7  ░ ░ ░ ░ ░
```

This task completes the build work for gate G6. M8's ops agent (G1) will use these tools.

## What you approve

- **A new C2 event, `limits`.** It beat two options. A new `hello` clears the terminal. No event leaves a wrong batch cap on screen. The cost is a small change in five readers: both hubs, the terminal store, the types and `check_trace`.
- **`set_limits` calls the replica directly, not the router.** The router does not forward `/admin`. This keeps the Go change to the hub only.
- **`--url` takes the router or one replica.** The `/health` body tells the two apart.
- **A lower limit stops nothing.** A lower `max_num_seqs` waits for rows to finish. A lower `max_in_flight` gives 503 to new requests only.

Open questions:

1. The recorded session runs `claude -p` once against the fake fleet. That is one extra agent run. Recommended: yes, and commit the transcript to `docs/mcp-session/`.
2. Should the repo hold a `.mcp.json` so that Claude Code in this repo finds the server? Recommended: no. Claude Code would ask about it in each session, and the server needs a running fleet. The README gives the `claude mcp add` command instead.

## What can go wrong

- The follower misses requests that arrived before it connected. `requests` says whether it is connected.
- Any local process can change the limits. The bind to 127.0.0.1 and the `Host` check are the only boundary, as for chat.
- `httpx2` becomes a runtime dependency. The `mcp` SDK also brings `cryptography` and `pyjwt`.
- A wrong `limits` fold in the terminal shows a wrong batch cap. A store test covers it.

## Words

| Word | Meaning |
|---|---|
| MCP | Model Context Protocol: a JSON-RPC protocol that lets an agent call tools on a server. |
| stdio transport | The agent starts the server as a child process and talks through its stdin and stdout. |
| follower | The task in `ullm mcp` that reads the telemetry stream and keeps request state. |
| `SetLimits` | The ticket that carries a new `max_num_seqs` to the engine thread. |

## Learn from this slice

A control that changes engine state must use the same path as other engine input. The API thread puts a ticket on the inbound queue, and the engine thread applies it between steps. So the scheduler never needs a lock.

A value can live on the thread that reads it. `max_in_flight` is read only on the API thread, so it changes there with no ticket.

Test yourself: why does a lower `max_num_seqs` not preempt running rows?

<details><summary>Answer</summary>

Preemption throws away KV work and costs a new prefill. The cap only limits admission, in `Scheduler._fits`. So the batch shrinks as rows finish, and no work is lost.

</details>

## Result

**DONE.** The proof is VERIFIED at `d5b4b37`. The review is READY at `be13ffa`, and the fix commits after `d5b4b37` are covered. `make ci` passed at `86ccfb4`. The equivalence suite passed (21 tests), and the eval gate scored 20 of 20.

Changes against the plan:

- One unreachable replica no longer fails `kv`, `config` or `metrics`. That replica gets an `error` field, and `metrics` returns `samples` and `errors`. Both reviewers found this.
- The `ullm_kv_max_concurrent_seqs` gauge now follows the `limits` event. A reviewer found that it stayed at the start value.
- The MCP follower now applies each `limits` event to its `hello`. So `config` shows one cap, not two.
- `set_limits` on a stopped engine raises `Unavailable`. `/admin/limits` then answers 503.
- `/admin` refuses any request that carries `Origin`. Any page on the terminal port passes its CORS check. You chose this fix.
- `requests` names each replica by its URL, as `config` does. The first recorded session showed the mismatch.
- The recording script keeps only the messages. The raw stream holds your rate limits and credential expiry. The script now removes its work directory at exit.
- `QUALITY.md` now counts `core` plus `runner` at 2,717 lines. You chose to update the figure.

Not proven:

- `/admin/limits` with a stopped engine was not tried on a live server. A client test covers it, and the code maps the error to 503.
- No `make bench-smoke`. You agreed that the change adds no work for each step.

Passes to later slices:

- E16 adds the policy switch.
- Every `ullm serve` reports the same replica name, `r1`. So rids such as `r1-2` repeat across replicas. The agent in the session noticed this. Add a `--replica` flag to `ullm serve`.

Read these yourself:

- `src/ullm/core/client.py` `set_limits`: no ticket is sent before every check passes.
- `src/ullm/telemetry/check.py` `_Caps`: admissions are held to the current cap, and steps to the highest cap seen.
- `router/internal/telemetry/hub.go` `kept` and `cached.keep`: a late reader gets the newest `kv.snapshot` and `limits` in arrival order.

