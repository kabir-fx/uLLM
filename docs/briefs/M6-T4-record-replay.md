# M6-T4: Router record mode and workload D

**State:** built and checked. You approved the design and the recommended answers.
**Decision record:** [0051](../decisions/0051-workload-d-record-replay.md) (the full design, for agents) · **Spec:** roadmap M6-T4 (R7, B2)

## The goal

The router can record the requests of real agent sessions. The bench replays them against `ullm serve` and reports the prefix-cache hit rate and TTFT for each turn.

## The problem

- Workloads A, B and C are made from chat datasets. No workload has the shape of an agent. An agent sends a long system prompt, tool schemas, and a history that grows each turn.
- Qwen3-0.6B cannot drive a coding agent (DEC-12). A stronger model must make the sessions, and the replay must not depend on the replies of Qwen3-0.6B.
- The bench `Message` type takes only text messages. An agent sends `tools`, `tool` messages and assistant `tool_calls`.
- Claims come from sessions with a twin and B5 conditions (decision 0016). A one-off replay gives no claim.
- The trace holds prompt text. It must not hold your home path, and you read it before it goes into the public repo.

## How it works

```
opencode x4 ──▶ ullm-router --record trace.jsonl ──▶ ullm serve (Qwen3-8B 4-bit)
                        │
                        ▼
make_workload_d ──▶ bench/workloads/d.json ──▶ bench.session (pace "recorded")
                                                   │  cache off (twin) and cache on
                                                   ▼
                                             bench.turns ──▶ turns.md, README, CLAIMS
```

1. `router/internal/record`: it writes one line for each chat request, before routing. The line has the time since start and the body.
2. `scripts/capture_workload_d.sh`: it starts the 8B model and the router, then runs four `opencode run` tasks. They run in two lanes of two, the second 30 s behind. Each task works in its own copy of the repo under `/tmp`.
3. `bench/make_workload_d.py`: it checks each body with the server's own request model. It counts prompt tokens as the server does. It finds the sessions and turns, and it refuses a body with your home path.
4. `bench/schema.py`: `TraceWorkload` and `TraceRequest` keep the messages and tools as the agent sent them.
5. `bench/loadgen.py` and `bench/session.py`: a group with `pace: "recorded"` sends each request at its recorded time.
6. `bench/turns.py`: it writes the table for each turn number.

## What you get at the end

- `ullm-router --record <file>` on any router run.
- `bench/workloads/d.json`, which you read before the commit.
- A session in `bench/results/m6/d/` and its `turns.md`. It compares `ullm serve` with the prefix cache on and off.
- A README section for workload D and a new row in `docs/CLAIMS.md`.
- Go tests: concurrent requests give complete lines. An existing file refuses the start. A write error ends with exit 1.
- Python tests: the converter finds sessions and refuses bad bodies, and the recorded loop keeps the offsets.
- An integration test: the real router records a request, and the converter reads the file.

What you do not get yet:

- Workload D through the router with two replicas. M5-T6 measures routing.
- Workload D in the final matrix. M7-T1 does that.

## Where this puts the project

```
M5  █ █ █ ░ ░ ░
M6  █ █ █ ▓ ░
M7  ░ ░ ░ ░ ░
```

After this slice, M6-T5 (the MCP server) is the last task of M6.

## What you approve

The design is in decision 0051. You answered these questions.

1. **Output length.** The agent recommends 256 tokens for each turn. The other option takes the length of the recorded reply. A fixed cap is simpler, and the reply length changes the hit rate very little.
2. **What the session compares.** The agent recommends `ullm serve` with the cache on against the cache off, with no router. A router with two replicas is the work of M5-T6.
3. **Installs on this Mac.** The capture needs opencode at a pinned version and Qwen3-8B 4-bit, about 4.6 GB. The agent recommends that it installs both and runs the capture. You then read the trace before the commit.
4. **Capture replica.** The first capture used `mlx_lm.server`. It sends no headers during a long prefill. So the router's 30 s timeout cut the first requests, and no session started. You chose `ullm serve` with the 8B model instead.

## What can go wrong

- The replay sends the replies of the 8B model as history. A turn can reuse only the prompt of the turn before. So the hit rate is lower than a live agent gets, and the results say so.
- The recorded times include the slow 8B model. The replay waits for these times, so one block takes as long as the capture.
- A long agent prompt can pass the context of Qwen3-0.6B. Then the request fails with 400, and the session marks it as failed.
- opencode can change its prompts between versions. The pinned version and the committed trace keep the replay the same.

## Words

| Word | Meaning |
|---|---|
| trace | The file that the router writes: one line for each request, with its time and body. |
| workload D | The trace after the converter checked it, with sessions, turns and prompt lengths. |
| recorded pace | The replay sends each request at its time in the trace, with no wait for replies. |
| hit rate | The share of the prompt tokens that the engine took from its prefix cache. |

## Learn from this slice

A replay of recorded requests is repeatable, but it is not the same as a live agent. The history holds the replies of the capture model. So the cache can reuse the previous prompt, but not the previous reply.

An open loop sends requests at fixed times. A slow server then gets more open requests, as in real traffic. A closed loop waits for a reply, so it hides the queue.

Test yourself: why does the converter count prompt tokens with the server's own code?

<details>
<summary>Answer</summary>

The session compares the prompt length in each reply with the workload. Another count gives a false mismatch, and the session marks the run as not valid.

</details>

## Result

- **State:** built and checked. Proof VERIFIED at `fa3734b`. Review READY at `2ea1fcd` after fixes. `make ci` green at `2ea1fcd`.
- **What you get:** `ullm-router --record <file>`, workload D (22 requests in 9 opencode sessions), the recorded pace, and `turns.md`.
- **What it showed:** the prefix cache serves 72.8% of workload D's prompt tokens on Qwen3-0.6B bf16. By turn: 32.1% at 1, 82.4% at 2-4, 97.8% at 5-9. Paired TTFT on ÷ off 0.250, E2E 0.432, TPOT 1.008. TTFT p50 falls from 6,551 ms to 632 ms. This is a lower bound, because the history holds the 8B model's replies.
- **What changed from the design:** the capture ran on `ullm serve`, not `mlx_lm.server`. It ran in two lanes of two tasks. The bash tool lost `rg` and `git diff`, which could run a program or write a file. The replay had at most 2 requests in flight, not 8. The record is 0051, because #53 took 0050.
- **Still open, your call:** an identical retry becomes a new session in the converter. A failed bind leaves an empty trace, which blocks the rerun. `summary.md` labels the group with its warm-up concurrency.
