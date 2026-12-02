# 0055: The final benchmark matrix: open-loop sessions, goodput, and the rest of B4

**Status:** accepted (the author chose the recommended answer to every question before any logic was written) · **Task:** M7-T1 (B2, B3, B4, B5, B6) · **Follows:** 0014, 0016, 0028, 0042, 0051

## Context

- M7-T1 asks for workloads A–D, both load modes, all baselines, goodput, on Qwen3-1.7B for the headline tables.
- The author decided (this task, before design):
  1. This task builds the harness now and proves it with smoke sessions. The full matrix runs on the idle Mac after `/gate M3`, `/gate M4`, `/gate M6` and M5-T6, still inside M7-T1. The task is ticked only after that run.
  2. vllm-metal and vllm-mlx each run from their own pinned environment, outside `uv.lock`. A failed setup is documented with what was tried. Ollama runs Qwen3-1.7B at its closest quantization, stated with the results (`bench/results/m7/README.md`, B6).
  3. Goodput targets: TTFT ≤ 1,000 ms and TPOT ≤ 50 ms.
  4. Matrix: workload A with every engine, closed loop at c1, c2, c4, c8, c16, and an open-loop rate sweep to the knee. Workloads B, C and D at c8 (D at its recorded pace) with `ullm` and `mlx_lm.server`, cache on and off.
- `bench.session` runs two paces: `closed` (`loadgen.closed_loop`) and `recorded` (`loadgen.recorded_loop`, 0051). `loadgen.open_loop` (Poisson arrivals, seeded) exists, but only `bench.control` calls it.
- `session._model_dir` resolves `{model}` to `DEFAULT_MODEL`'s snapshot only. `ullm serve --model` takes a registry key; `qwen3-1.7b-bf16` is in the registry (`scripts/fetch_models.py --list`), not downloaded.
- `target.ready` waits for `GET /health` to return 200, then reads `GET /v1/models`.
- Nothing in `bench/` computes goodput.
- Committed sessions keep their `group.json`, and `analysis.load_session` validates it with `Group`. A schema change must still read every committed group.
- PyPI (checked this session): `vllm-mlx` 0.6.0 (Python ≥ 3.10), `vllm-metal` 0.1.0 (Python 3.12–3.13). Ollama 0.40.17 is installed, with no model pulled.
- The benchmark Mac has 16 GB. At c16, batched `mlx_lm.server` failed on Qwen3-0.6B with a Metal out-of-memory error (0028 item 4).

## Decision

1. **`pace: "open"` in `Group`**, with a new field `rate_per_s`. The validator requires `rate_per_s` when the pace is `open` and refuses it otherwise. Old group files have no `rate_per_s` and still load. In a block, `Session.chunk` sends the measured requests with `open_loop(..., rate_per_s, seed=group.seed + block)`. Every engine in a block gets the same prompts at the same offsets, so the per-prompt ratio of 0016 still pairs like with like. Warm-ups stay closed at `concurrency`, as in the recorded pace.
2. **`model` in `Group`**, a registry key, default `DEFAULT_MODEL.key`. `{model}` resolves to that key's snapshot. A new placeholder `{model_key}` resolves to the key itself, for `ullm serve --model {model_key}`. One field names the model, so the launches cannot disagree on it.
3. **`health` in `EngineSpec`**, default `"/health"`. `target.ready` polls that path. Ollama 0.40.17 answers `GET /health` with 404 and `GET /` with 200, so its `health` is `/`.
4. **Goodput** in `bench.analysis`. A constant `SLO = Slo(ttft_ms=1000, tpot_ms=50)`. A measured request meets it when it did not fail, its TTFT ≤ 1,000 ms, and its TPOT ≤ 50 ms. A reply of one token has no TPOT and meets on TTFT alone; so does a longer reply that arrives in one streamed chunk, since its TPOT cannot be measured. Goodput is the share of measured requests that meet it, per engine and regime, with a 95% block-bootstrap interval. It is a column of the absolute table in `summary.md`, and one table per regime in `--sweep`. Its header states both targets. It is absolute, not a ratio to the baseline.
5. **`--sweep` over rates.** `sweep_sessions` orders sessions by their load: concurrency for closed groups, `rate_per_s` for open ones. It refuses a mix of the two. A column reads `c8` or `2.0/s`.
6. **Baseline environments.** `bench/baselines/vllm-mlx/` and `bench/baselines/vllm-metal/` each hold a `pyproject.toml` and a `uv.lock` that pin the package and its tree, with hashes. A launch runs `uv run --locked --project bench/baselines/<name> ...`. `scripts/baselines.sh` syncs both and pulls the Ollama model. The exact serve flags of each, and whether each honours `chat_template_kwargs` (thinking off), are found in the first smoke and written into this record before the B5 run.
7. **Ollama** runs `env OLLAMA_HOST=127.0.0.1:{port} OLLAMA_NUM_PARALLEL=16 OLLAMA_CONTEXT_LENGTH=2048 ollama serve`, so it may batch as many sequences as `ullm --max-num-seqs 16`. Model tag `qwen3:1.7b-fp16`, the closest to bf16 that Ollama publishes. Its `model` is that tag, not the snapshot. See Findings for the context length, the thinking switch and its template.
8. **Groups and the run.** `bench/groups/m7-a-c{1,2,4,8}.json` (baseline `mlx-lm-batched-no-cache` and its twin, then `ullm`, `mlx-lm-batched`, `vllm-mlx`, `vllm-metal`, `ollama`, and at c1 `mlx-lm-sequential-no-cache`). `m7-a-c16.json` takes `ullm` as baseline and twin against `vllm-mlx`, `vllm-metal` and `ollama` (the author's choice after the c16 smoke; see Findings). `bench/groups/m7-a-r{1..5}.json`, one per rate, with the c8 engines, 24 prompts and 8 closed warm-ups a chunk. `bench/groups/m7-{b,c}-c8.json` and `m7-d.json` take the M3 and M6 groups with `model: "qwen3-1.7b-bf16"`. Footprint limits come from smoke sessions, as in 0028 item 4. An engine that fails a smoke at one load leaves that group, with its error in this record. `make bench-m7` runs every session and the three mlx-lm attempts, then `bench.steps`, `bench.stall`, `bench.memory`, `bench.turns`, and two sweeps: `closed.md` over c1 to c8 and `open.md` over the five rates. A sweep needs one baseline, so c16 stands in its own `summary.md`. `bench/results/m7/README.md` explains each gap (B6).
9. **The rates** are fixed after the closed-loop smokes and before the B5 run. They are five fractions, 0.25 to 1.25, of the request rate that `ullm` reaches at c16 on workload A. From the c16 smoke (`ullm` sent 30 requests in 73.0 s, 0.411 requests/s): 0.103, 0.205, 0.308, 0.411 and 0.514 requests/s.

## Findings from the smokes

One-block smoke sessions on the benchmark Mac (16 GB), on battery with apps open. Footprints are peaks over the server's process group; limits are the peak rounded up to the next GB plus 1 GB (0028 item 4).

1. **vllm-mlx 0.6.0** installs from PyPI. Its tree pins mlx 0.32.5 and mlx-lm 0.31.3, apart from the project's. Flags: `--continuous-batching --max-num-seqs 16`.
2. **vllm-metal.** PyPI's `vllm-metal` 0.1.0 is stale, and `vllm` 0.20.2 from PyPI fails on macOS: `nvidia-cudnn-frontend` has no macOS wheel. The project installs the release wheels by direct URL: vLLM v0.34.0 `+cpu` (cp38-abi3) and `vllm_metal` 0.34.0 (cp312), with torch 2.14.0 stable. Its lock also brings mlx 0.32.4 and mlx-lm from git at `4cfc647`. The upstream installer puts a torch nightly on top; a nightly cannot be pinned again, so stable is kept. Without `--max-model-len 8192` it sizes its KV cache for 40,960 tokens and refuses to start: "KV cache needed 4.38 GiB > 2.31 GiB available".
3. **Ollama thinking.** It ignores `chat_template_kwargs` and `think: false`. `"reasoning_effort": "none"` in the body turns thinking off. Both vllm engines honour `chat_template_kwargs`. Mean output over the c8 smoke: 165.9 tokens for `ollama`, 166.2 to 169.1 for the others.
4. **Ollama template.** It runs llama-server with `--chat-template chatml --no-jinja`, so its prompts are a few tokens longer (20 against 16 on a probe). The author chose `own_template: true`: Ollama is excused from the prompt-length check, and the Liveness line names it with its count. A baseline may not set it.
5. **Ollama context.** By default it runs `-c 65536 -np 16`: 4,096 tokens a slot, 7,168 MiB of KV cache preallocated, a 13.8 GB footprint, and 4.5 GB of swap at c8. Workload A's longest request is 1,033 tokens (793 prompt, 298 out), so `OLLAMA_CONTEXT_LENGTH=2048` covers it twice over. Footprint then: 5.0 GB at c1, 6.6 GB at c16, and 9.7 GB at 0.103/s in the verifier's smoke, so every Ollama limit is 11 GB.
6. **c16.** `mlx-lm-batched` failed 42 requests (out of memory), and the session stopped before `vllm-mlx`. The baseline `mlx-lm-batched-no-cache` peaked at 12.4 GB, swap grew, and its TTFT p50 was 39.0 s. The author chose `ullm` as the c16 baseline; both mlx-lm engines leave c16. A smoke of that group ran 230 requests with 0 failures; `vllm-mlx` peaked at 13.2 GB.
7. **Workloads B to D on 1.7B.** Qwen3-0.6B-bf16 and Qwen3-1.7B-bf16 ship the same `tokenizer.json` and `tokenizer_config.json` (sha256 checked), so the committed workloads' prompt counts hold. `mlx-lm-batched` with its cache failed 30 requests on B. `mlx-lm-batched-no-cache` failed 38 on C at a 13.1 GB footprint, and peaked at 12.5 GB on B without failures. On D, `mlx-lm-batched` with its cache failed 16 of 22 requests at 13.0 GB, so the session stopped before `mlx-lm-batched-no-cache`; its D limit takes its C peak. The B, C and D mlx-lm sessions stay attempts, as in 0042.
8. **Open loop.** At 0.514/s `mlx-lm-batched` failed 20 of 24 requests at 13.0 GB; at 0.411/s, 21 of 24 at 13.2 GB. It leaves r4 and r5. Its closed c8 rate was 0.217 requests/s, and open loop does not cap the requests in flight. At 0.308/s it served 24 of 24 at a 12.4 GB peak, so it stays in r1 to r3. `vllm-mlx` alone at 0.514/s served 24 of 24 at a 13.2 GB peak. The mlx-lm baseline peaked at 12.4 GB at 0.308/s and above.
9. **Swap.** Swap grew in most smokes, with about 3.5 GB of apps open and swap already in use at the start. Whether the idle Mac stays out of swap with mlx-lm at 12.2 to 12.5 GB (`m7-a-c8`, `m7-a-r3` to `r5`, `m7-b-c8`) is known only from the B5 run (guess: borderline). A session that swaps is DISCARDED and kept, as M2's c16 was (0028).

10. **Peaks behind the other limits** (GB). `ullm`: 4.4 at c1, 5.9 at c8, 7.7 at c16, 7.4 at 0.411/s, 10.9 on B with the cache off, 8.8 on B with it on, 10.6 on C, 11.7 on D cache off and 12.1 on D cache on. `vllm-metal`: 5.9 at every load. `vllm-mlx`: 5.2 at c1, 11.1 at c8. The mlx-lm baseline: 4.3 at c1, 9.3 at c8; the open-loop groups take its 12.4 peak at 0.308/s and at 0.514/s (10.5 at 0.411/s) for every rate, r1 and r2 included. c2 and c4 take c8's limits (0028 item 4).
11. **Ollama pin.** `scripts/baselines.sh` refuses any Ollama but 0.40.17, and any `qwen3:1.7b-fp16` whose weights layer is not `sha256:ac95b7f0…4279c6`, the weights these smokes ran.

## Alternatives considered

- **A load union in `Group`** (`load: Closed(concurrency) | Open(rate) | Recorded`): it makes a closed group with a rate impossible by type. But every committed `group.json` holds `concurrency` and `pace`, and the evidence is not rewritten. A validator gives the same refusal at load time.
- **A separate open-loop runner** beside `bench.session`: it would copy the session lifecycle, the twin, the regimes and the gates. One runner keeps one way to run a session.
- **Goodput targets in each group file:** they would be fixed before each run, as the constant is. But two homes for one pair of numbers can drift. The author chose one pair.
- **Goodput as good requests per second:** it mixes throughput into a share. B3 defines goodput as a share.
- **Ollama's default quantization (Q4_K_M):** further from bf16 than fp16.

## Consequences

- M7-T1 stays open after this pull request's harness. Its box is ticked after the B5 run and `bench/results/m7/` are committed.
- Open-loop output tok/s below the knee equals the offered rate, for every engine. Tables say so: below the knee, TTFT, TPOT and goodput carry the comparison.
- Ollama runs other weights and another runtime. Its rows compare deployments, not kernels, and their token counts differ from uLLM's.
- Two pinned environments outside `uv.lock` enter the repo (rule 12). CI does not sync them.
