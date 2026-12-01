# 0054: The final benchmark matrix: open-loop sessions, goodput, and the rest of B4

**Status:** accepted (the author chose the recommended answer to every question before any logic was written) · **Task:** M7-T1 (B2, B3, B4, B5, B6) · **Follows:** 0014, 0016, 0028, 0042, 0051

## Context

- M7-T1 asks for workloads A–D, both load modes, all baselines, goodput, on Qwen3-1.7B for the headline tables.
- The author decided (this task, before design):
  1. This task builds the harness now and proves it with smoke sessions. The full matrix runs on the idle Mac after `/gate M3`, `/gate M4`, `/gate M6` and M5-T6, still inside M7-T1. The task is ticked only after that run.
  2. vllm-metal and vllm-mlx each run from their own pinned environment, outside `uv.lock`. A failed setup is documented with what was tried. Ollama runs Qwen3-1.7B at its closest quantization, stated in every table.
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
3. **`health` in `EngineSpec`**, default `"/health"`. `target.ready` polls that path. Ollama answers on `/` and has no `/health` (inferred, checked in the first smoke).
4. **Goodput** in `bench.analysis`. A constant `SLO = Slo(ttft_ms=1000, tpot_ms=50)`. A measured request meets it when it did not fail, its TTFT ≤ 1,000 ms, and its TPOT ≤ 50 ms. A reply of one token has no TPOT and meets on TTFT alone. Goodput is the share of measured requests that meet it, per engine and regime, with a 95% block-bootstrap interval. It is a column of the absolute table in `summary.md`, and one table per regime in `--sweep`. Its header states both targets. It is absolute, not a ratio to the baseline.
5. **`--sweep` over rates.** `sweep_sessions` orders sessions by their load: concurrency for closed groups, `rate_per_s` for open ones. It refuses a mix of the two. A column reads `c8` or `2.0/s`.
6. **Baseline environments.** `bench/baselines/vllm-mlx/` and `bench/baselines/vllm-metal/` each hold a `pyproject.toml` and a `uv.lock` that pin the package and its tree, with hashes. A launch runs `uv run --locked --project bench/baselines/<name> ...`. `scripts/baselines.sh` syncs both and pulls the Ollama model. The exact serve flags of each, and whether each honours `chat_template_kwargs` (thinking off), are found in the first smoke and written into this record before the B5 run.
7. **Ollama** runs `env OLLAMA_HOST=127.0.0.1:{port} OLLAMA_NUM_PARALLEL=16 ollama serve`, so it may batch as many sequences as `ullm --max-num-seqs 16`. Model tag `qwen3:1.7b-fp16`, the closest to bf16 that Ollama publishes (checked at pull). Its `model` is that tag, not the snapshot.
8. **Groups and the run.** `bench/groups/m7-a-c{1,2,4,8,16}.json` (baseline `mlx-lm-batched-no-cache` and its twin, then `ullm`, `mlx-lm-batched`, `vllm-mlx`, `vllm-metal`, `ollama`, and at c1 `mlx-lm-sequential-no-cache`). `bench/groups/m7-a-r{…}.json`, one per rate. `bench/groups/m7-{b,c}-c8.json` and `m7-d.json` take the M3 and M6 groups with `model: "qwen3-1.7b-bf16"`. Footprint limits come from smoke sessions, as in 0028 item 4. An engine that fails a smoke at one load leaves that group, with its error in this record. `make bench-m7` runs every session, `bench.steps`, `bench.turns`, and writes `bench/results/m7/comparison.md`. `bench/results/m7/README.md` explains each gap (B6).
9. **The rates** are fixed after the closed-loop smokes and before the B5 run. They are five fractions, 0.25 to 1.25, of the request rate that `ullm` reaches at c16 on workload A. The figures go into this record.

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
