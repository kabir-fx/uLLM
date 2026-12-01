"""What a constraint costs per decode step, paired (decision 0049).

Two parts, on Qwen3-0.6B bf16:

1. The runner: one 8-row decode step with every row masked, and the same step with no
   masks, alternating on the same sequences, so drift hits both alike. The mask allows every
   token, so the tokens and the KV are the same in both; only the sampler's work differs.
2. The engine thread: ``allowed()`` then ``accept()`` for each token of the committed
   constrained replies of the M6-T3 bf16 run, replayed through their own schemas' grammars.

    uv run python -m scripts.mask_cost --out bench/results/m6/t3-mask-cost
"""

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from bench.analysis import nearest_rank
from bench.conditions import environment
from evals import data
from evals.run import refusal

from ullm.models import DEFAULT_MODEL
from ullm.runner.base import DecodePlan, PrefillPlan, SamplingParams, mask_bytes
from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer, load_mlx
from ullm.server.grammar import Grammars, JsonSchema

ROWS = 8
STEPS = 200  # pairs of steps
PROMPT = 64
BLOCK = 16
REPLIES = Path("evals/results/m6/t3-qwen3-0.6b-bf16/constrained_items.jsonl")


def _runner_ms(runner: MLXRunner) -> tuple[list[float], list[float]]:
    vocab = runner.info().vocab_size
    every = bytes([0xFF]) * mask_bytes(vocab)
    greedy = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=None)
    held: dict[int, int] = {}
    last: dict[int, int] = {}

    def table(seq: int) -> tuple[int, ...]:
        return tuple(seq * 4096 + i for i in range(-(-held[seq] // BLOCK)))

    for seq in range(ROWS):
        runner.add(seq, greedy)
        held[seq] = PROMPT
        prompt = tuple(1000 + seq * 7 + i for i in range(PROMPT))
        (last[seq],) = runner.execute(PrefillPlan(seq, prompt, 0, table(seq))).tokens
    seqs = tuple(range(ROWS))
    plain: list[float] = []
    masked: list[float] = []
    for step in range(2 * STEPS):
        for seq in seqs:
            held[seq] += 1
        masks = (every,) * ROWS if step % 2 else ()
        plan = DecodePlan(seqs, tuple(last[s] for s in seqs), tuple(table(s) for s in seqs), masks)
        result = runner.execute(plan)
        last = dict(zip(seqs, result.tokens, strict=True))
        (masked if masks else plain).append(result.total_ms)
    return plain, masked


def _constraint_us(runner: MLXRunner, tokenizer: MLXTokenizer) -> tuple[list[float], int]:
    info = runner.info()
    grammars = Grammars.from_json(tokenizer.tokenizer_json(), info.vocab_size, info.eos_token_ids)
    schemas = {item.id: item.schema for item in data.jsonschemabench()}
    per_token: list[float] = []
    replies = 0
    for line in REPLIES.read_text().splitlines():
        item = json.loads(line)
        if item["outcome"] != "valid":
            continue
        constraint = grammars.compile(JsonSchema(schemas[item["id"]]))
        constraint.allowed()  # the first mask: at arrival, not in a decode step
        replies += 1
        for token in tokenizer.wrapped.encode(item["content"], add_special_tokens=False):
            start = time.perf_counter()
            constraint.accept(token)
            constraint.allowed()
            per_token.append((time.perf_counter() - start) * 1e6)
    return per_token, replies


def main() -> int:
    parser = argparse.ArgumentParser(prog="scripts.mask_cost")
    parser.add_argument("--out", type=Path, required=True, help="a new results directory")
    args = parser.parse_args()
    if (refused := refusal(args.out)) is not None:
        print(refused, file=sys.stderr)
        return 2
    env = environment(used_powermetrics=False, started=datetime.now(UTC))
    runner, tokenizer = load_mlx(DEFAULT_MODEL)
    plain, masked = _runner_ms(runner)
    per_token, replies = _constraint_us(runner, tokenizer)
    result = {
        "model": DEFAULT_MODEL.key,
        "rows": ROWS,
        "step_pairs": STEPS,
        "prompt_tokens": PROMPT,
        "decode_step_ms": {
            "plain": {"p50": nearest_rank(plain, 50), "p99": nearest_rank(plain, 99)},
            "masked": {"p50": nearest_rank(masked, 50), "p99": nearest_rank(masked, 99)},
        },
        "constraint_us_per_token": {
            "replies": replies,
            "tokens": len(per_token),
            "p50": nearest_rank(per_token, 50),
            "p99": nearest_rank(per_token, 99),
            "max": max(per_token),
        },
    }
    args.out.mkdir(parents=True)
    (args.out / "mask_cost.json").write_text(json.dumps(result, indent=2) + "\n")
    ended = datetime.now(UTC).isoformat(timespec="seconds")
    (args.out / "env.json").write_text(
        env.model_copy(update={"ended": ended}).model_dump_json(indent=2) + "\n"
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
