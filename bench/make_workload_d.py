"""Workload D (B2): a router trace of agent sessions, checked and sized with uLLM's tokenizer
(decision 0050).

    uv run python -m bench.make_workload_d <trace.jsonl> --capture <capture.json>

The trace comes from ``ullm-router --record`` (``scripts/capture_workload_d.sh`` writes both
files). Read ``bench/workloads/d.json`` before committing it: it holds the agent's prompts.
"""

import argparse
import getpass
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from bench.make_workload_a import TEMPLATE_KWARGS
from bench.schema import Capture, Frozen, TraceRequest, TraceWorkload
from pydantic import JsonValue, ValidationError

from ullm.models import DEFAULT_MODEL
from ullm.runner.base import Tokenizer
from ullm.server.schemas import ChatCompletionRequest

OUT = Path("bench/workloads/d.json")
MAX_TOKENS = 256  # the author's call (decision 0050)
KEPT = ("messages", "tools", "tool_choice")
# Every target gets these anew from the load generator (rule 7).
REPLACED = frozenset(
    {
        "model",
        "stream",
        "stream_options",
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "chat_template_kwargs",
    }
)


class TraceError(ValueError):
    pass


class _Line(Frozen):
    offset_ms: float
    body: dict[str, JsonValue]


def _read(lines: Iterable[str], forbidden: Sequence[str]) -> list[tuple[int, _Line]]:
    read = []
    for number, text in enumerate(lines, start=1):
        try:
            line = _Line.model_validate_json(text)
        except ValidationError as e:
            raise TraceError(f"line {number}: not a trace line: {e.errors()[0]['msg']}") from None
        if any(s in text for s in forbidden):
            raise TraceError(f"line {number}: holds a forbidden string (a home path or user name)")
        if unknown := sorted(line.body.keys() - REPLACED - set(KEPT)):
            raise TraceError(f"line {number}: fields neither kept nor replaced: {unknown}")
        read.append((number, line))
    if not read:
        raise TraceError("the trace has no requests")
    return sorted(read, key=lambda item: item[1].offset_ms)


def _prompt_tokens(tokenizer: Tokenizer, number: int, fields: dict[str, JsonValue]) -> int:
    """The prompt's length as ``ullm serve`` renders it."""
    try:
        request = ChatCompletionRequest.model_validate(
            {**fields, "model": "trace", "chat_template_kwargs": TEMPLATE_KWARGS}
        )
    except ValidationError as e:
        error = e.errors()[0]
        raise TraceError(
            f"line {number}: ullm serve would refuse it: {error['loc']}: {error['msg']}"
        ) from None
    messages = [m.template() for m in request.messages]
    return len(tokenizer.render(messages, TEMPLATE_KWARGS, tools=request.template_tools))


def convert(
    lines: Iterable[str], capture: Capture, tokenizer: Tokenizer, *, forbidden: Sequence[str]
) -> TraceWorkload:
    read = _read(lines, forbidden)
    first = read[0][1].offset_ms
    histories: list[list[JsonValue]] = []  # each session's last messages, by session - 1
    requests: list[TraceRequest] = []
    for number, line in read:
        fields = {k: line.body[k] for k in KEPT if k in line.body}
        prompt_tokens = _prompt_tokens(tokenizer, number, fields)
        raw = fields["messages"]
        messages = raw if isinstance(raw, list) else []  # the server's model checked it
        extends = [
            i for i, h in enumerate(histories) if len(h) < len(messages) and messages[: len(h)] == h
        ]
        if extends:
            session = max(extends, key=lambda i: (len(histories[i]), -i)) + 1
            histories[session - 1] = messages
        else:
            histories.append(messages)
            session = len(histories)
        turn = 1 + sum(r.session == session for r in requests)
        requests.append(
            TraceRequest.model_validate(
                {
                    **fields,
                    "id": f"d-s{session}-t{turn}",
                    "session": session,
                    "turn": turn,
                    "offset_s": round((line.offset_ms - first) / 1000, 6),
                    "max_tokens": MAX_TOKENS,
                    "prompt_tokens": prompt_tokens,
                }
            )
        )
    return TraceWorkload(
        kind="trace",
        name="D",
        capture=capture,
        tokenizer=f"{DEFAULT_MODEL.repo}@{DEFAULT_MODEL.revision}",
        chat_template_kwargs=TEMPLATE_KWARGS,
        requests=tuple(requests),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("trace", type=Path)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)

    from ullm.runner.mlx_runner import load_mlx  # MLX exists only on Apple Silicon

    _, tokenizer = load_mlx(DEFAULT_MODEL)
    capture = Capture.model_validate_json(args.capture.read_text())
    forbidden = (str(Path.home()), getpass.getuser())
    try:
        workload = convert(
            args.trace.read_text().splitlines(), capture, tokenizer, forbidden=forbidden
        )
    except TraceError as e:
        print(f"{args.trace}: {e}", file=sys.stderr)
        return 1
    args.out.write_text(workload.model_dump_json(indent=1) + "\n")
    sessions = max(r.session for r in workload.requests)
    lengths = sorted(r.prompt_tokens for r in workload.requests)
    print(
        f"wrote {len(lengths)} requests in {sessions} sessions to {args.out}: prompt tokens "
        f"min {lengths[0]}, median {lengths[len(lengths) // 2]}, max {lengths[-1]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
