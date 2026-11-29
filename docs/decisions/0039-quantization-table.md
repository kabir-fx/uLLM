# 0039: The quantization trade-off table: three runs on one setup, on AC power, generated into the README

**Status:** accepted · **Task:** M4-T2 (Q5)

## Context

Decision 0036 built `evals.run`, which scores one pinned model and writes `result.json` and `env.json`. Q5 compares bf16, 8-bit and 4-bit. Gate G4 wants the table generated from committed results. Decision 0036 left the run conditions for the table's speed and memory figures to this task. The M4-T1 bf16 run was on battery power. `bench.conditions.environment` marks a tree `dirty` when `git status --porcelain` shows anything, untracked files included.

## Decision

1. **Conditions** (the author's choice): `evals.table.table` refuses a run that is not on AC power, whose Low Power Mode is on or unknown, that ran from a dirty tree, or that has no server footprint. It also refuses runs that differ in commit, chip, memory, macOS, mlx, mlx-lm, dataset hashes, prompt suffix, `max_tokens`, chat template arguments, perplexity window or item count. It needs exactly one run each of bf16, 8bit and 4bit, and orders the columns that way.
2. **Speed and memory** (the author's choice) are the GSM8K run's own `output_tok_s` and `server_peak_footprint_bytes`: one request at a time through `ullm serve`, prefill and HTTP included. The table says they are not a benchmark under B5. There is no separate decode benchmark.
3. **Home** (the author's choice): a Quantization section of `README.md`, between `evals.table` markers. `bench.readme.splice` takes the markers as arguments, so both generated tables share it. `make readme` rewrites both. `tests/integration/test_eval_table_readme.py` in `ci-core` fails when the table drifts from the committed runs.
4. **Exact match carries its binomial standard error** in points, `sqrt(p(1 - p) / n)`, beside the perplexity's delta-method error. A reader can then see which gaps are noise.
5. **`make evals-quant`** runs the three models into a temporary directory outside the tree, moves them into `evals/results/m4/t2-qwen3-0.6b-{bf16,8bit,4bit}/` after the last one ends, and then runs `evals.table`. It refuses to start when any of those directories exists. Inside the tree, the bf16 results would be untracked when the 8-bit run starts, so the 8-bit and 4-bit runs would record `dirty: true` and the table would refuse them.
6. **The machine is idle by instruction, not by check.** `env.json` records `containers` and `top_processes`, but the table does not refuse on them. The committed runs had no Docker daemon (`containers: null`). At the start of the 4-bit run, `top_processes` shows `syspolicyd` at 98.7% CPU and `textunderstandingd` at 60.7%, so its speed can be low.

## Alternatives considered

- **Record the power source only.** It lets a battery run into the table, and battery power moved the M4-T1 run's speed. Lost on 1.
- **Full B5** (a twin, warm-ups, `powermetrics`, Peak and Sustained). The evals are not a benchmark (0036, point 7), and the machinery is far larger. Lost on 2.
- **A results file only** (`evals/results/m4/table.md`). The table is a headline claim, and the README already holds one generated table. Lost on 3.
- **Ignore untracked files in `dirty`.** It changes `bench.conditions` for every benchmark, and an untracked file can change what runs. Lost on 5.

## Consequences

- The committed runs (claims row 48) ran at `793bd60`, from 04:25 to 05:03 UTC on 2026-11-29. The bf16 run's 200 replies equal the M4-T1 battery run's byte for byte, so power changes speed, not output.
- The runs used the engine at `793bd60`, before M3-T5's prefix cache and M3-T6's preemption merged. The table's figures describe that engine. A rerun on a later commit is a new setup.
- A change to the prompt, the cap, the scoring, a dataset or the libraries needs all three runs again, and `make evals-quant` makes them in one command.
- M4-T3 can set its CI threshold from these runs. M6-T2 adds a tool-call row with new runs of all three.
