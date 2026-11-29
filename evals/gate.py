"""The CI eval gate (Q7, decision 0043): 20 GSM8K items through ``ullm serve``, one at a
time, greedy. It fails when fewer are correct than the committed baseline minus ``MARGIN``.

    uv run python -m evals.gate --model qwen3-0.6b-bf16 --out DIR

Writes ``result.json``, ``items.jsonl``, ``env.json`` and ``server.log`` into a new directory.
Exits 0 at or above the threshold, 1 below it or when a request fails, and 2 when the output
directory or the baseline is refused. With no baseline committed yet, it records the run and
exits 2.
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from bench.conditions import environment
from evals import data, exact_match
from evals.run import free_port, refusal
from evals.schema import GateResult, GateSetup
from pydantic import ValidationError

from ullm.models import MODELS

# The first 20 items qwen3-0.6b-bf16 answered correctly in evals/results/m4/t2-qwen3-0.6b-bf16.
ITEMS = (0, 1, 6, 9, 10, 11, 14, 16, 18, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32)
MARGIN = 2
BASELINE_MODEL = "qwen3-0.6b-bf16"
# bf16 on GitHub's hosted macos-26 runner, whose GPU drifts from an M4's at near-ties (0006).
BASELINE = Path(__file__).parent / "results/m4/t3-gate-runner-bf16/result.json"


def setup(model: str) -> GateSetup:
    return GateSetup(
        model=model,
        items=ITEMS,
        datasets={data.GSM8K: data.SHA256[data.GSM8K]},
        prompt_suffix=exact_match.PROMPT_SUFFIX,
        max_tokens=exact_match.MAX_TOKENS,
        chat_template_kwargs=exact_match.CHAT_TEMPLATE_KWARGS,
    )


def baseline() -> GateResult | None:
    """The committed baseline, or None before one is committed."""
    if not BASELINE.exists():
        return None
    return GateResult.model_validate_json(BASELINE.read_text())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the CI eval gate for one model.")
    parser.add_argument("--model", choices=sorted(MODELS), default=BASELINE_MODEL)
    parser.add_argument("--out", type=Path, required=True, help="a new results directory")
    args = parser.parse_args(argv)
    out: Path = args.out
    try:
        bar = baseline()
    except ValidationError as e:
        print(f"the baseline at {BASELINE} is not a gate result: {e}", file=sys.stderr)
        return 2
    if bar is not None and bar.setup != setup(BASELINE_MODEL):
        print(f"the baseline at {BASELINE} asked another setup: {bar.setup}", file=sys.stderr)
        return 2
    if (refused := refusal(out)) is not None:
        print(refused, file=sys.stderr)
        return 2
    env = environment(used_powermetrics=False, started=datetime.now(UTC))

    out.mkdir(parents=True, exist_ok=True)
    port = free_port()
    launch = (
        f"{sys.executable} -m ullm.cli serve --model {args.model} --port {port}"
        " --max-num-seqs 1 --telemetry off"
    )
    every = data.gsm8k()
    summary, items = exact_match.run(launch, port, [every[i] for i in ITEMS], out / "server.log")

    result = GateResult(setup=setup(args.model), exact_match=summary)
    (out / "items.jsonl").write_text("".join(i.model_dump_json() + "\n" for i in items))
    (out / "result.json").write_text(result.model_dump_json(indent=2) + "\n")
    ended = datetime.now(UTC).isoformat(timespec="seconds")
    (out / "env.json").write_text(
        env.model_copy(update={"ended": ended}).model_dump_json(indent=2) + "\n"
    )
    if bar is None:
        print(
            f"no baseline at {BASELINE}: a bf16 run on the hosted runner becomes it;"
            f" this run is in {out}",
            file=sys.stderr,
        )
        return 2
    threshold = bar.exact_match.correct - MARGIN
    passed = summary.correct >= threshold
    print(
        f"{args.model}: {summary.correct}/{summary.items} correct, threshold {threshold}"
        f" (baseline {bar.exact_match.correct} - {MARGIN}): {'pass' if passed else 'FAIL'};"
        f" the run is in {out}"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
