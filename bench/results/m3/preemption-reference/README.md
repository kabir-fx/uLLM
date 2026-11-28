# The rule 1 reference after a forced preemption (decision 0038)

Qwen3-0.6B bf16, the 10 golden prompts, 64 tokens, batch 1, `MLXRunner` driven directly. Each
sequence is released after `k` sampled tokens (`k` in 1, 3, 8, 17, 33, 50), added again, and
prefilled with its prompt and those tokens: every block recomputed (`recompute`), or its full
blocks reused (`hit`). `env.txt` names the commit, machine, power and versions.

    PYTHONPATH=. uv run python bench/results/m3/preemption-reference/plain.py 64   # plain.txt
    PYTHONPATH=. uv run python bench/results/m3/preemption-reference/restarted.py  # restarted.txt

- `plain.txt`: against the committed goldens (plain mlx-lm), compared up to the golden's own
  length. A line names each run that differs, with the golden's top-2 margin there.
  `base_ok=False` only means the golden stopped before 64 tokens. Exact: 53, 53 and 54 of 60.
- `restarted.txt`: against mlx-lm restarted from the same context (with `hit`, mlx-lm's own
  decode cache trimmed to the same block boundary). Exact: 60 of 60 in both modes.

`tests/equivalence/test_runner_equivalence.py` holds the second comparison as a test (claim 46).
