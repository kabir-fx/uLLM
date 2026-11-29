# M4-T2: Full quantization run and the trade-off table

**State:** in build. You read the result when `/build` reports.
**Decision record:** [0039](../decisions/0039-quantization-table.md) (the full design, for agents) · **Spec:** roadmap M4-T2 (Q5)

## The goal

The README shows what 8-bit and 4-bit weights cost in quality, and what they give in speed and memory. A script makes the table from committed runs, and CI fails when the two disagree.

## The problem

- M4-T1 scored bf16 only, and that run used battery power.
- Q5 wants bf16, 8-bit and 4-bit side by side, on the same prompt, cap and datasets.
- Gate G4 wants the table generated from committed results (rule 7).
- Speed changes with the power source and with other work on the Mac. Quality does not change, because decoding is greedy and one request runs at a time.
- An untracked file makes `env.json` record a dirty tree. So a second run in the tree sees the first run's results.

## How it works

```
make evals-quant
   │  evals.run for bf16, then 8bit, then 4bit, into a temp folder
   ▼
evals/results/m4/t2-qwen3-0.6b-{bf16,8bit,4bit}/   (moved in after the last run)
   │
   ▼
evals.table ── checks the conditions and the setup ──► README.md, between the markers
                                                        ▲
             tests/integration/test_eval_table_readme.py: the table equals a fresh one
```

1. `Makefile`, target `evals-quant`: refuses to start when a `t2-*` folder exists. It runs the three models outside the tree, moves the results in, and writes the table.
2. `evals/table.py`, `table`: refuses a run off AC power, with Low Power Mode on or unknown, or from a dirty tree. It also refuses runs that differ in commit, machine, libraries or eval settings.
3. `evals/table.py`, `main`: puts the table into `README.md` with `bench.readme.splice`, which now takes its markers.
4. `make readme`: writes the benchmark table and the quantization table.

The agent found the dirty-tree problem before the first run, from `bench/conditions.py:180`.

## What you get at the end

The Quantization section of `README.md` shows this table. It comes from runs at `793bd60` on AC power, with Docker stopped. At the start of the 4-bit run, its `env.json` shows `syspolicyd` at 98.7% CPU. So the 4-bit speed can be low.

| Qwen3-0.6B | bf16 | 8-bit | 4-bit |
|---|---|---|---|
| WikiText-2 perplexity | 23.12 ± 0.14 | 23.19 ± 0.14 | 27.17 ± 0.17 |
| GSM8K exact match | 64.5% ± 3.4 | 65.5% ± 3.4 | 46.5% ± 3.5 |
| Output tok/s | 68.5 | 103.1 | 137.7 |
| Server peak footprint | 1.77 GiB | 1.26 GiB | 0.99 GiB |

New tests:

- `tests/unit/test_eval_table.py`: the table has every figure in the right column. It refuses each bad condition and each change of setup.
- `tests/integration/test_eval_table_readme.py`: the README table equals the table from the committed runs.

What you do not get yet:

- The CI gate on about 20 items: M4-T3.
- A tool-call row: M6-T2.
- A speed figure under the B5 conditions: these speeds come from the eval run.

## Where this puts the project

```
M4  T1 █  T2 ▓  T3 ░
```

After this slice, M4-T3 can set its CI threshold from these runs.

## Choices the agent made

You chose AC power and one setup, the README as the home, and the speed of the eval run itself. You can still change the choices below before `/ship`:

- The table shows the binomial standard error of exact match. Without it, 131 against 129 looks like a gain, but it is noise.
- The table does not refuse a run with Docker containers. You did not answer that question. Your runs had no Docker daemon.
- `make evals-quant` writes outside the tree first. Otherwise the 8-bit and 4-bit runs record a dirty tree.

## What can go wrong

- Other work on the Mac lowers the speed figures. The table cannot see it. `env.json` records the busiest processes, so a reader can check.
- The run stops on one model. The temp folder keeps the earlier results, and the tree stays clean. You start again.
- A change to a library version changes the setup. The table then refuses the old runs until you run all three again.

## Words

| Word | Meaning |
|---|---|
| setup | The commit, machine, libraries and eval settings of a run. |
| binomial standard error | The spread of a share of right answers, `sqrt(p(1 - p) / n)`. |

## Learn from this slice

Quality and speed need different conditions. Greedy decoding with one request at a time gives the same replies on any power source. The bf16 run on AC power gave the 200 replies of the M4-T1 run on battery, byte for byte. So the table needs strict conditions only for the speed figures.

A generated table is a claim with a test. The test reads the committed runs and builds the table again. When a person edits a figure by hand, CI fails.

**Test yourself:** why does `make evals-quant` write its results outside the tree first?

<details><summary>Answer</summary>

`env.json` marks the tree dirty when `git status` shows any file, untracked ones included. The bf16 results are untracked when the 8-bit run starts. So the 8-bit and 4-bit runs record a dirty tree, and the table refuses them.

</details>

## Result

Empty until `/build` reports.
