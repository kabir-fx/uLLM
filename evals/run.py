"""One eval run for one pinned model (Q5 and Q6, decisions 0036 and 0045): perplexity on
WikiText-2, then exact match on GSM8K and tool-call validity on BFCL through ``ullm serve``.
Writes ``result.json``, ``items.jsonl``, ``tool_items.jsonl``, ``env.json`` and
``server.log`` into a new results directory.

    uv run python -m evals.run --model qwen3-0.6b-bf16 --out evals/results/m4/qwen3-0.6b-bf16

Exits 0 when the run finished, 1 when the model is not downloaded or a request fails, and 2
when the output directory is refused.
"""

import argparse
import socket
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from bench.conditions import environment
from evals import data, exact_match, perplexity, tool_calls
from evals.schema import EvalResult

from ullm.models import DEFAULT_MODEL, MODELS


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def refusal(out: Path) -> str | None:
    """Why ``out`` cannot take a new run, or None when it can."""
    if out.exists() and not out.is_dir():
        return f"{out} is not a directory: choose a new directory"
    if out.exists() and any(out.iterdir()):
        return f"{out} already holds files: choose a new directory"
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Q5 evals for one model.")
    parser.add_argument("--model", choices=sorted(MODELS), default=DEFAULT_MODEL.key)
    parser.add_argument("--out", type=Path, required=True, help="a new results directory")
    args = parser.parse_args(argv)
    out: Path = args.out
    if (refused := refusal(out)) is not None:
        print(refused, file=sys.stderr)
        return 2
    spec = MODELS[args.model]
    # Before any output exists, so `dirty` describes the code that ran.
    env = environment(used_powermetrics=False, started=datetime.now(UTC))

    model, tokenizer = perplexity.load(spec)
    ppl = perplexity.measure(
        model, perplexity.windows(tokenizer.encode(data.wikitext()), perplexity.WINDOW)
    )
    del model

    out.mkdir(parents=True, exist_ok=True)

    def launch(port: int) -> str:
        return (
            f"{sys.executable} -m ullm.cli serve --model {spec.key} --port {port}"
            " --max-num-seqs 1 --telemetry off"
        )

    port = free_port()
    summary, items = exact_match.run(launch(port), port, data.gsm8k(), out / "server.log")
    port = free_port()
    validity, tool_items = tool_calls.run(launch(port), port, data.bfcl(), out / "server.log")

    result = EvalResult(
        model=spec.key,
        repo=spec.repo,
        revision=spec.revision,
        dtype=spec.dtype,
        datasets=dict(data.SHA256),
        prompt_suffix=exact_match.PROMPT_SUFFIX,
        max_tokens=exact_match.MAX_TOKENS,
        chat_template_kwargs=exact_match.CHAT_TEMPLATE_KWARGS,
        perplexity=ppl,
        exact_match=summary,
        tool_calls=validity,
    )
    (out / "items.jsonl").write_text("".join(i.model_dump_json() + "\n" for i in items))
    (out / "tool_items.jsonl").write_text("".join(i.model_dump_json() + "\n" for i in tool_items))
    (out / "result.json").write_text(result.model_dump_json(indent=2) + "\n")
    ended = datetime.now(UTC).isoformat(timespec="seconds")
    (out / "env.json").write_text(
        env.model_copy(update={"ended": ended}).model_dump_json(indent=2) + "\n"
    )
    print(
        f"{spec.key}: perplexity {ppl.perplexity:.3f} ± {ppl.standard_error:.3f},"
        f" exact match {summary.correct}/{summary.items},"
        f" tool calls valid {validity.valid}/{validity.items},"
        f" {summary.output_tok_s:.1f} output tok/s"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
