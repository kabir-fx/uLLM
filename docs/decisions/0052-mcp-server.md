# 0052: MCP server over the router and the replicas

**Status:** accepted · **Task:** M6-T5 (A4) · **Follows:** DEC-10, 0020, 0045, 0050 · **Amends:** A4

## Context

- A4: a small MCP server over the engine and router. Read tools: current metrics, active and recent requests, KV statistics, configuration, latest benchmark summary. Control tools, local only: switch scheduling policy, change admission limits. Usable from a coding agent. Proof: an MCP client test in CI that lists tools and calls one, and a recorded session of an agent using it.
- The engine has one ordering policy, FCFS: the waiting deque's order. Decision 0020 left the policy interface to E16, which adds it with its second policy. A policy switch has nothing to switch.
- `max_num_seqs` lives in `Scheduler`, on the engine thread (rule 2). `max_in_flight` lives in `EngineClient`, on the API thread. Both come from the frozen `EngineConfig`, fixed at start. Nothing changes them at runtime.
- `hello.limits` (C2) carries `max_num_seqs`. The terminal reads its batch cap from it (`terminal/src/stats.ts:29`). A new `hello` resets the terminal's store (`terminal/src/store.ts:80`). The Python `Hub` and the Go fan-in keep the newest `hello` and `kv.snapshot` per replica for a late reader.
- What exists to read: each replica's `/health` (alive, in flight, waiting, running, `kv` usage) and `/metrics`; the router's `/health` (each replica's `addr` as `127.0.0.1:<port>`, healthy, in flight, breaker) and `/metrics`; one merged `/telemetry/stream` on the router, each frame tagged by replica address (0050); the same stream on a lone replica, tagged by its replica name. No endpoint lists requests: they exist only as `req.*` events. Committed runs are `bench/results/**/summary.md` beside `env.json`, whose `started` is an ISO time.
- MCP SDK: `mcp` 2.3.0 (`.venv/.../mcp/server/mcpserver/server.py`): `MCPServer(name, instructions=..., lifespan=...)`, `@server.tool()` takes a typed function and builds the input schema from its annotations, `server.run("stdio")`. `mcp.Client(server)` takes an `MCPServer` in process, or `StdioServerParameters(command, args)` to launch one (`mcp/client/client.py:270`, `mcp/client/stdio.py:94`). FastMCP is gone in 2.x.
- The author decided (this task): control covers admission limits only, and the policy switch moves to E16. The MCP server runs as its own stdio process. It uses the official SDK, pinned.

## Decision

1. **Process.** `ullm mcp --url URL [--bench-dir bench/results]` serves MCP over stdio. `URL` is the router or one replica, `http://127.0.0.1:<port>` or `http://localhost:<port>`. Any other host exits 2, so no control call leaves the machine. The process talks to uLLM only through HTTP. It imports `ullm.telemetry.events` to parse frames, and nothing from `core` or `runner`.
2. **Replicas.** Each tool call reads `URL/health`. A body with `replicas` is the router: the replicas are its `addr` values, each made `http://<addr>`. Otherwise `URL` is the only replica. An address that is not loopback is dropped and logged.
3. **Telemetry follower.** The server's lifespan runs one task that reads `URL/telemetry/stream` and folds each frame into `Requests`. At each connection it reads `URL/health` and folds each frame under its replica's URL: `http://<tag>` behind a router, `URL` for a lone replica, so every tool names a replica the same way. A `hello` for a replica clears its active requests. `req.arrived` adds an active request, `req.admitted` marks it running, `req.finished` and `req.aborted` move it to `recent`, a ring of the newest 100. It keeps each replica's newest `hello`, with its `limits` replaced by each `limits` event. `config` reads current limits from `/admin/limits`, which also has `max_in_flight`. On a cut or a refused connection it waits 1 s and connects again. A request that arrived before the follower connected is not listed. The counts from `/health` stay exact.
4. **Tools.** Six, each returning JSON (structured output):
   - `metrics(prefix="ullm_")`: every sample whose name starts with `prefix`, from the router's and each replica's `/metrics`, parsed with `prometheus_client.parser`, as `samples` of `{target, name, labels, value}`, and `errors` by target for a target that could not be read.
   - `requests(limit=20)`: the active requests (rid, replica, `waiting` or `running`, prompt tokens, age in ms) and the newest `limit` of `recent` (rid, replica, reason, usage, timings), and whether the follower is connected.
   - `kv()`: per replica, `/health`'s load and `kv` (`KvUsage`, which has the block size and count).
   - `config()`: per replica, `hello` (model, version, commit, source, limits, kv) and `GET /admin/limits`. For a router, its replica list with health and breaker.
   - A replica that cannot be read gets an `error` in `kv` and `config`, and the other replicas still answer: an ops agent needs these tools most when a replica is down.
   - `bench_summary()`: the committed run with the newest `env.json` `started` that has a `summary.md`: its path, `started`, `commit`, and the text.
   - `set_limits(replica, max_num_seqs=None, max_in_flight=None)`: `POST /admin/limits` on one replica, named by its address as `config()` lists it. It returns the replica's new limits. The tool description says what a lower value does (item 6).
5. **Admin endpoint.** `ullm serve` adds `GET /admin/limits` and `POST /admin/limits`. Both return `{"max_num_seqs": n, "max_in_flight": m}`. The POST body is `{"max_num_seqs"?: int, "max_in_flight"?: int}`, at least one, no other field: `max_num_seqs` in 1 to `MAX_OWNERS`, `max_in_flight` at least 1. A bad body is 400 in OpenAI's error format. A content type other than `application/json` is refused, as for chat, so a page cannot post a simple form. The `Host` check (`_LocalHosts`) already applies. A request with an `Origin` header is refused (400): any page on the terminal's port passes its CORS check, and a browser always sends `Origin`, so the controls stay with local processes (the author's call). The router does not forward `/admin`.
6. **Engine control path.** `EngineClient.set_limits(max_num_seqs=None, max_in_flight=None) -> EngineLimits` and `EngineClient.limits() -> EngineLimits`. `max_in_flight` changes on the API thread, where it is read. `max_num_seqs` goes to the engine thread as a new ticket, `SetLimits(max_num_seqs)`, so only the engine thread touches the scheduler (rule 2). The engine applies it at its next ticket drain, before its next schedule, through `Scheduler.set_max_num_seqs`. A lower `max_num_seqs` preempts nobody: admission waits until fewer rows run. A lower `max_in_flight` ends nobody: new requests get 503 `queue_full` until open requests fall below it. `limits()` returns the values last set, which the engine applies before its next step.
7. **C2 `limits` event.** After it applies `SetLimits`, the engine emits `{"type": "limits", "t", "limits": Limits}` with the same `Limits` as `hello`. The Python `Hub` and the Go fan-in keep the newest `limits` since a replica's `hello` and replay it after `hello` (and `kv.snapshot`) to a late reader. The terminal store replaces `hello.limits` with it, so the batch cap follows. The schema stays v1: a reader that does not know `limits` was never written, since every reader is in this repo and regenerates its types. `check_trace` accepts it.
8. **Proof.** A core-job test launches `ullm serve --fake` and `ullm mcp --url` over stdio with `mcp.Client`, lists the tools, and calls each one. A `router`-marked test does the same behind the real router with two fake replicas and checks that `set_limits` changes one replica's `/admin/limits` and its `limits` event. The recorded agent session: `claude -p` with `--mcp-config` pointing at `ullm mcp`, against two `ullm serve --fake` replicas behind the router with a client sending chat requests, answers questions and changes one limit. `scripts/record_mcp_session.sh` runs it with no built-in tools and no setting sources. `scripts/render_mcp_session.py` keeps only the messages and a short result, because the raw stream holds local paths, the account's rate limits and credential expiry. The script refuses output that holds the home path or user name. The session and its Markdown rendering are committed under `docs/mcp-session/`.
9. **Dependency.** `mcp==2.3.0`. It brings `httpx2` (already a dev dependency, now a runtime one), `pyjwt`, `cryptography`, `sse-starlette`, `python-multipart`, `mcp-types`. The protocol and its version handshake are not the proof of work here, and its client drives the CI test.

## Sketch

```python
# ullm/core/engine.py
@dataclass(frozen=True, slots=True)
class SetLimits:
    max_num_seqs: int  # checked: 1..MAX_OWNERS


Ticket = Submit | Abort | SetLimits | Shutdown


# ullm/core/scheduler.py
class Scheduler:
    def set_max_num_seqs(self, n: int) -> None: ...


# ullm/core/client.py
@dataclass(frozen=True, slots=True)
class EngineLimits:
    max_num_seqs: int
    max_in_flight: int


class EngineClient:
    def limits(self) -> EngineLimits: ...
    def set_limits(
        self, *, max_num_seqs: int | None = None, max_in_flight: int | None = None
    ) -> EngineLimits: ...  # ValueError on bad values


# ullm/telemetry/events.py
class LimitsChanged(_Model):
    type: Literal["limits"] = "limits"
    t: Ms
    limits: Limits


# ullm/mcp/requests.py: pure, no I/O
class Requests:
    def fold(self, frame: Frame) -> None: ...
    def active(self) -> list[ActiveRequest]: ...  # age at the replica's newest frame
    def recent(self, limit: int) -> list[EndedRequest]: ...  # newest first
    def hellos(self) -> dict[str, Hello]: ...  # by replica URL


# ullm/mcp/server.py
def build(url: str, bench_dir: Path, http: httpx2.AsyncClient) -> MCPServer: ...
def local_url(url: str) -> str: ...  # ValueError off this machine
def latest_run(bench_dir: Path) -> Run | None: ...
```

## Consequences

- The catalog's policy switch is not built. E16 adds it with the policy interface and its second policy. A4 gets an *As built* note.
- `limits` is a C2 event that every reader must handle: Python hub, Go hub, terminal store, `check_trace`, the Prometheus observer (`ullm_kv_max_concurrent_seqs`) and the MCP follower.
- `/admin/limits` changes engine behaviour on a request from any local process. The bind to 127.0.0.1 and the `Host` check are the boundary, as for chat. `max_in_flight` has no upper bound: a caller past that boundary can already send the load itself.
- `EngineClient.set_limits` raises `Unavailable` once the engine has stopped, and the endpoint answers 503.
- The follower sees only requests that arrived while it was connected.

## Alternatives

- **MCP inside `ullm serve` over HTTP**: one server per replica and no view across the router. The author chose stdio.
- **A hand-written JSON-RPC layer**: about 150 lines and the protocol's version handshake to own. The author chose the SDK.
- **Send a new `hello` with the new limits**: the terminal resets its store on `hello` and loses the run's requests.
- **No event, `hello.limits` stays the start value**: the terminal shows a batch cap the engine no longer keeps.
- **Controls through the router** (`/admin` forwarded to a named replica): Go code for a path one local process uses. The MCP process reads the replica list and calls the replica.
- **An `--url` for the router only**: a lone `ullm serve` is the common setup, and its `/health` already tells the two apart.
- **A `requests` endpoint in the engine**: a new API over state the event stream already carries.
