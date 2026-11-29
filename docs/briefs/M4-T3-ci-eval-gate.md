# M4-T3: CI eval gate

**State:** in build. You read this to follow the build.
**Decision record:** [0043](../decisions/0043-ci-eval-gate.md) (the full design, for agents) · **Spec:** roadmap M4-T3 (Q7, F2)

## The goal

A new CI job asks `ullm serve` 20 GSM8K questions. The job fails when fewer answers are correct than the committed baseline minus 2.

## The problem

- Today no CI check reads the quality of the output. `make equivalence` holds token IDs to mlx-lm (rule 1), but a change in mlx-lm or the weights moves both sides together.
- The `mlx` job takes 24 to 29 minutes, and its timeout is 30 minutes. The eval cannot go into that job.
- On the hosted runner, greedy output drifts from the M4 at near-ties (decision 0006). So the baseline must come from the runner.
- On the first 20 items, bf16 scores 9 and 4-bit scores 7. A noise margin of 2 cannot tell them apart.
- Every figure must come from a committed result (rule 7).

## How it works

```
ci.yml job `evals` (macos-26)
   │  make ci-evals
   ▼
evals.gate ── 20 items, one at a time ──► ullm serve --max-num-seqs 1
   │
   ├─ writes result.json, items.jsonl, env.json, server.log (CI artifact)
   └─ compares with evals/results/m4/t3-gate-runner-bf16/result.json
        correct ≥ baseline − 2 → exit 0, else exit 1
```

1. `evals/gate.py`, `ITEMS`: the first 20 items that bf16 answers correctly in the committed M4-T2 run. A test derives them again from that run.
2. `evals/gate.py`, `main`: runs the items through `evals.exact_match.run`, writes the run, and compares it with the baseline.
3. `Makefile`, target `ci-evals`: runs the gate for `EVAL_GATE_MODEL`, bf16 by default. `make ci` runs it too.
4. `.github/workflows/ci.yml`, job `evals`: runs `make ci-evals` and uploads the run. A manual run can name another model, so you can show a degraded model turn the job red.

The agent measured the subset on the committed M4-T2 runs. bf16 scores 20, 8-bit 18, and 4-bit 12.

The agent then ran the job on the hosted runner seven times. bf16 scored 18 in all five runs that ended. The first two runs gave the same 20 replies. 4-bit scored 10. One bf16 run stopped on a GPU timeout of the runner. On your M4, bf16 scores 20 and 4-bit 12.

## What you get at the end

- A CI job named `evals` on every pull request, and a required check on `main`. It takes about 4 minutes, beside the `mlx` job's 24 to 29.
- The threshold is 16: the runner baseline of 18 minus 2.
- `make ci-evals` and `make ci-evals EVAL_GATE_MODEL=qwen3-0.6b-4bit` on your Mac.

What you do not get yet:

- A gate on perplexity or on tool calls. Tool calls arrive with M6-T2.

## Choices the agent made

You chose the subset and the baseline from the runner. You chose no retry after a GPU timeout. The agent adds the required check. You can still change these choices before `/ship`.

- The gate takes the bf16 baseline for every model. A 4-bit run is measured against the bf16 bar, so it can fail.
- The baseline file names its items. The gate refuses a baseline whose items differ from `ITEMS`.

## What can go wrong

- The subset holds only items that bf16 solves. So the score is not an accuracy figure, and the README does not show it.
- The runner's virtual GPU can time out during a decode step. One of seven runs failed so. Then the job is red, and you run it again.
- A new mlx or mlx-lm version can move a near-tie on the runner. Then the job can fail with no change in uLLM. The fix is a new baseline run and a new decision.

## Words

| Word | Meaning |
|---|---|
| baseline | The committed gate run of bf16 on the hosted runner. |
| threshold | The baseline's correct count minus 2. |

## Result
