# 0043: CI eval gate: 20 GSM8K items bf16 solved, against a baseline from the hosted runner

**Status:** accepted · **Task:** M4-T3 (Q7, F2)

## Context

Q7 asks for about 20 items in CI against a threshold of baseline minus a small noise margin, so that a real quality drop turns CI red. Gate G4 asks that a deliberately degraded configuration turn the gate red. The harness of decision 0036 scores GSM8K through `ullm serve`, one request at a time, greedy, thinking off, with a 512-token cap.

Measured before the design, from the committed M4-T2 runs (`evals/results/m4/t2-qwen3-0.6b-*/items.jsonl`):

- On the first 20 items, bf16 scores 9, 8-bit 11 and 4-bit 7. A margin of 2 cannot tell 4-bit from bf16 there.
- On the first 20 items that bf16 answers correctly (indices 0, 1, 6, 9, 10, 11, 14, 16, 18, 22 to 32), bf16 scores 20, 8-bit 18 and 4-bit 12.

The `mlx` CI job took 24 to 29 minutes in the last eight green runs, against its 30-minute timeout. Decision 0006 found that greedy output on the hosted runner's GPU diverges from an M4's at near-ties.

## Decision

1. **Items** (the author's choice): `evals.gate.ITEMS`, the first 20 items `qwen3-0.6b-bf16` answered correctly in `evals/results/m4/t2-qwen3-0.6b-bf16/`. A test derives them again from that run. The gate's score is therefore a regression signal against bf16's own behaviour, not an accuracy figure, and no document reports it as one.
2. **Baseline from the runner** (the author's choice): `evals/results/m4/t3-gate-runner-bf16/` is the `evals` job's artifact from CI run 46299706734 at `e650c9c`, on GitHub's `macos-26` runner (`Apple M1 (Virtual)`, 3 cores): 18 of 20. Run 46300147267 at the same commit gave the same 20 replies. On the M4 at the same commit the gate scored 20 of 20, with replies equal to M4-T2's, and only 6 of the runner's 20 replies equal the M4's. A baseline from the author's Mac would not hold on the runner.
3. **Threshold:** `baseline.exact_match.correct - MARGIN`, `MARGIN = 2`, so 16. The gate passes at or above it. On one machine the run is deterministic (decision 0036, item 5, and the two runner runs above), so the margin covers runner-image drift at near-ties, not sampling noise.
4. **The bar is bf16's for every model.** `--model` names the configuration under test, and the baseline stays bf16's. A run of 8-bit or 4-bit is measured against it.
5. **Refusals.** The gate exits 2 when the baseline's `GateSetup` (model, items, dataset hash, prompt suffix, cap, template arguments) differs from the gate's, before the server starts. With no baseline file it runs, records the run, and exits 2. That is how the first runner run was taken. It refuses a results directory that holds files, as `evals.run` does.
6. **Its own CI job.** `evals (macOS arm64)` runs `make ci-evals` and uploads the run as the `eval-gate-<model>` artifact, even on failure. It cannot share the `mlx` job, whose time is near its timeout. `make ci` runs `ci-evals` too. The bf16 job took 3 min 54 s on the runner, so it does not lengthen the workflow, which waits for `mlx`.
7. **A manual run can name the model** (`workflow_dispatch` input `eval_model`, a choice of the three Qwen3-0.6B keys), so G4's demonstration can be repeated: `gh workflow run ci.yml --ref <branch> -f eval_model=qwen3-0.6b-4bit`.
8. **Required on `main`:** the author chose that the agent adds `evals (macOS arm64)` to the branch protection's required checks once the pull request's job is green.

## Measured on the runner

All on `macos-26`, one run of the `evals` job each, the artifact downloaded and read:

| Run | Commit | Model | Correct | Job |
|---|---|---|---|---|
| 46299706734 | `e650c9c` | bf16 | 18 (the baseline) | 3 min 54 s, exit 2 (no baseline yet) |
| 46300147267 | `e650c9c` | bf16 | 18, the same 20 replies | exit 2 |
| 46300725269 | `ca20521` | bf16 | none: a Metal GPU timeout on the 4th item | 1 min 40 s, red |
| 46300956646 | `ca20521` | 4-bit | 10, under 16 (`evals/results/m4/t3-gate-runner-4bit/`) | 2 min 32 s, red |
| 46301282879, 46301751570, 46302240821 | `ca20521` | bf16 | 18 each | 3 min 28 s to 4 min 19 s, green |

The failed bf16 run's `server.log` shows `[METAL] Command buffer execution failed: Caused GPU Timeout Error (kIOGPUCommandBufferCallbackErrorTimeout)` in `MLXRunner._decode`. The engine failed that request with a 503, and the gate stopped, as decision 0036 item 2 says. It is a fault of the runner's virtual GPU, not a score: 1 of these 7 runs. The `mlx` job's failed runs among the last 60 show no such timeout. The author chose no retry: the job goes red, and you rerun it.

Each `workflow_dispatch` run on a branch cancels the one before it (the workflow's `concurrency` group), so the runs above went one at a time.

## Alternatives considered

- **The first 20 items.** Unbiased, but on the committed runs 4-bit is 2 items under bf16, inside any honest margin. G4 would need some other degraded configuration.
- **A baseline from the author's M4 with a wider margin.** The margin would be a guess. The runner's 18 shows that the M4's 20 is not what the runner gives.
- **The gate inside the `mlx` job.** It would push that job past its 30-minute timeout.
- **Retry the run once on a server error.** Fewer red runs from the runner's GPU, but more code, and an engine fault that returns 503 also gets a second chance. The author chose no retry.
- **A binomial margin.** The run is deterministic on one machine, so a binomial error describes item sampling, which the fixed subset does not have.

## Consequences

- A Metal GPU timeout on the runner turns the job red (1 of 7 runs above). Rerun the job. Its `server.log` in the artifact names the error.

- A new mlx, mlx-lm or runner image can move a near-tie and fail the gate with no change in uLLM. The fix is a new baseline run on the runner and a new decision, not a wider margin.
- A change to the prompt, the cap, the scoring or the GSM8K copy changes `GateSetup`, so the gate refuses the baseline until a new one is committed.
- Perplexity and tool calls (Q6, M6-T2) are not gated.
