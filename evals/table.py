"""The README's quantization trade-off table, from the committed M6-T2 runs (Q5 and Q6,
decisions 0040 and 0045).

uv run python -m evals.table        # rewrite the table between the markers in README.md
"""

import argparse
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from bench.readme import splice
from bench.schema import RunEnv
from evals.schema import EvalResult, ToolCallValidity, ToolOutcome

RUNS = tuple(Path("evals/results/m6") / f"t2-qwen3-0.6b-{d}" for d in ("bf16", "8bit", "4bit"))
BEGIN = "<!-- evals.table: generated from evals/results/m6/t2-* by `make readme` -->"
END = "<!-- evals.table: end -->"
COLUMNS = {"bf16": "bf16", "8bit": "8-bit", "4bit": "4-bit"}
GIB = 2**30


class Run(NamedTuple):
    result: EvalResult
    env: RunEnv


def load(path: Path) -> Run:
    return Run(
        EvalResult.model_validate_json((path / "result.json").read_text()),
        RunEnv.model_validate_json((path / "env.json").read_text()),
    )


def table(runs: Sequence[Run]) -> str:
    if sorted(r.result.dtype for r in runs) != sorted(COLUMNS):
        raise SystemExit("the table needs one run each of bf16, 8bit, 4bit")
    ordered = sorted(runs, key=lambda r: list(COLUMNS).index(r.result.dtype))
    footprints: list[int] = []
    tools: list[ToolCallValidity] = []
    for r in ordered:
        if r.env.power.on_ac is not True:
            raise SystemExit(f"{r.result.model} did not run on AC power")
        if r.env.power.low_power_mode is not False:
            raise SystemExit(f"{r.result.model} ran without Low Power Mode known to be off")
        if r.env.dirty:
            raise SystemExit(f"{r.result.model} ran from a dirty tree")
        if (bytes_ := r.result.exact_match.server_peak_footprint_bytes) is None:
            raise SystemExit(f"{r.result.model} has no server footprint")
        footprints.append(bytes_)
        if r.result.tool_calls is None:
            raise SystemExit(f"{r.result.model} has no tool-call results")
        tools.append(r.result.tool_calls)
    setups = {
        (
            r.env.commit,
            r.env.chip,
            r.env.memory_gb,
            r.env.macos,
            r.env.libraries["mlx"],
            r.env.libraries["mlx-lm"],
            tuple(sorted(r.result.datasets.items())),
            r.result.prompt_suffix,
            r.result.max_tokens,
            tuple(sorted(r.result.chat_template_kwargs.items())),
            r.result.perplexity.window,
            r.result.exact_match.items,
            t.items,
        )
        for r, t in zip(ordered, tools, strict=True)
    }
    if len(setups) != 1:
        raise SystemExit(
            f"one setup (machine, commit, libraries, eval settings) per table: {setups}"
        )
    env, first = ordered[0].env, ordered[0].result
    items, cap = first.exact_match.items, first.max_tokens

    def row(label: str, cells: Sequence[str]) -> str:
        return f"| {label} | " + " | ".join(cells) + " |"

    def share(score: float, n: int) -> str:
        return f"{score:.1%} ± {100 * math.sqrt(score * (1 - score) / n):.1f}"

    malformed: tuple[ToolOutcome, ...] = (
        "invalid_json",
        "unknown_tool",
        "missing_argument",
        "unclosed",
    )

    ppl = [r.result.perplexity for r in ordered]
    em = [r.result.exact_match for r in ordered]
    lines = [
        row("Qwen3-0.6B", [COLUMNS[r.result.dtype] for r in ordered]),
        "|---" * (1 + len(ordered)) + "|",
        row("WikiText-2 perplexity", [f"{p.perplexity:.2f} ± {p.standard_error:.2f}" for p in ppl]),
        row(f"GSM8K exact match, {items} items", [share(e.score, e.items) for e in em]),
        row(f"No answer / cut off at {cap} tokens", [f"{e.no_answer} / {e.truncated}" for e in em]),
        row(
            f"BFCL tool calls valid, {tools[0].items} items",
            [share(t.score, t.items) for t in tools],
        ),
        row(
            "No call / malformed / off the schema",
            [
                f"{t.outcomes['no_call']} / {sum(t.outcomes[m] for m in malformed)}"
                f" / {t.outcomes['off_schema']}"
                for t in tools
            ],
        ),
        row("Output tok/s, one request at a time", [f"{e.output_tok_s:.1f}" for e in em]),
        row("Server peak footprint", [f"{b / GIB:.2f} GiB" for b in footprints]),
        "",
        "Perplexity ± its standard error (delta method, as mlx-lm's `eval_ppl`), over "
        f"{first.perplexity.tokens:,} tokens in {first.perplexity.window:,}-token windows. "
        "Exact match and tool-call validity ± their binomial standard error in points. Greedy, "
        "thinking off, one GSM8K prompt (decision 0036). A tool-call reply is valid when every "
        "call matches its tool's JSON Schema, BFCL `simple_python` and `multiple` (decision 0045). "
        "Output tok/s and the footprint come from the GSM8K run itself: "
        "through `ullm serve --max-num-seqs 1`, HTTP and prefill included. They are not a "
        "benchmark under B5. The footprint includes the KV blocks the prefix cache, on by "
        f"default, holds after the {items} GSM8K prompts (decision 0045). "
        f"{env.chip}, {env.memory_gb:g} GB, macOS {env.macos}; "
        f"mlx {env.libraries['mlx']}, mlx-lm {env.libraries['mlx-lm']}; "
        f"commit `{env.commit[:7]}`; on AC power, Low Power Mode off (decision 0040).",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.table")
    parser.add_argument("--readme", type=Path, default=Path("README.md"))
    args = parser.parse_args(argv)
    block = table([load(p) for p in RUNS])
    args.readme.write_text(splice(args.readme.read_text(), block, BEGIN, END))
    print(f"wrote the quantization table in {args.readme}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
