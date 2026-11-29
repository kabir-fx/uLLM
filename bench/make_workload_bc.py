"""Workloads B, shared prefix, and C, mixed (B2), from UltraChat, sized with uLLM's tokenizer.

    uv run python -m bench.make_workload_bc    # writes bench/workloads/b.json and c.json

B: every request has one system prompt of about 3,000 tokens, built from UltraChat answers,
then a short UltraChat question of its own. C: short UltraChat questions, with one prompt of
about 8,000 tokens at ``LONG_AT``, built from whole UltraChat turns. Both read the dialogues
in file order, from the same pinned revision as workload A, and use no dialogue twice.
Decision 0041 has the reasons.
"""

import random
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from bench.make_workload_a import SOURCE, TEMPLATE_KWARGS, dialogues, same_unsanitized
from bench.schema import Message, Workload, WorkloadRequest

from ullm.models import DEFAULT_MODEL
from ullm.runner.base import TemplateMessage

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXTokenizer

OUT = Path(__file__).resolve().parents[1] / "bench" / "workloads"
SEED = 0
COUNT_B = 64
COUNT_C = 48
LONG_AT = 16  # after two waves at concurrency 8, so rows are decoding when it arrives
SYSTEM_PROMPT = (2500, 3500)  # B's system prompt rendered alone, target 3,000
SHORT_PROMPT = (20, 300)  # a question rendered alone
LONG_PROMPT = (7900, 8192)
MIN_OUTPUT, MAX_OUTPUT = 50, 300
SYSTEM_TARGET = 3000
NOTES = (
    "You are a helpful assistant. Use these notes from earlier conversations when they help.\n\n"
)
SUMMARY = "Summarize the conversations below in five bullet points.\n\n"


def _render(tokenizer: "MLXTokenizer", messages: list[TemplateMessage]) -> int:
    return len(tokenizer.render(messages, TEMPLATE_KWARGS))


def _system_prompt(tokenizer: "MLXTokenizer", source: Iterator[list[str]]) -> str:
    """First answers, whole, until the system prompt alone renders to ``SYSTEM_TARGET`` tokens."""
    text = NOTES
    for turns in source:
        if len(turns) < 2:
            continue
        candidate = f"{text}{turns[1].strip()}\n\n"
        n = _render(tokenizer, [{"role": "system", "content": candidate}])
        if n > SYSTEM_PROMPT[1]:
            continue
        text = candidate
        if n >= SYSTEM_TARGET:
            return text.rstrip()
    raise ValueError("UltraChat ran out before the system prompt was long enough")


def _questions(tokenizer: "MLXTokenizer", source: Iterator[list[str]]) -> Iterator[str]:
    """First user turns that render alone within ``SHORT_PROMPT``, with no control-token text."""
    for turns in source:
        messages: list[TemplateMessage] = [{"role": "user", "content": turns[0]}]
        if SHORT_PROMPT[0] <= _render(tokenizer, messages) <= SHORT_PROMPT[1] and same_unsanitized(
            tokenizer, messages
        ):
            yield turns[0]


def _long_prompt(tokenizer: "MLXTokenizer", source: Iterator[list[str]]) -> str:
    """Whole turns after ``SUMMARY`` until the prompt renders within ``LONG_PROMPT``."""
    text = SUMMARY
    for turns in source:
        for turn in turns:
            candidate = f"{text}{turn.strip()}\n\n"
            n = _render(tokenizer, [{"role": "user", "content": candidate}])
            if n > LONG_PROMPT[1]:
                continue
            text = candidate
            if n >= LONG_PROMPT[0]:
                return text.rstrip()
    raise ValueError("UltraChat ran out before the long prompt was long enough")


def _request(
    tokenizer: "MLXTokenizer", rid: str, messages: list[TemplateMessage], rng: random.Random
) -> WorkloadRequest:
    if not same_unsanitized(tokenizer, messages):
        raise ValueError(f"{rid} holds control-token text")
    return WorkloadRequest(
        id=rid,
        messages=tuple(Message.model_validate(m) for m in messages),
        max_tokens=rng.randint(MIN_OUTPUT, MAX_OUTPUT),
        prompt_tokens=_render(tokenizer, messages),
    )


def _workload(name: str, requests: list[WorkloadRequest]) -> Workload:
    return Workload(
        name=name,
        source=SOURCE,
        tokenizer=f"{DEFAULT_MODEL.repo}@{DEFAULT_MODEL.revision}",
        chat_template_kwargs=TEMPLATE_KWARGS,
        seed=SEED,
        requests=tuple(requests),
    )


def build() -> tuple[Workload, Workload]:
    from ullm.runner.mlx_runner import load_mlx  # MLX exists only on Apple Silicon

    _, tokenizer = load_mlx(DEFAULT_MODEL)
    source = dialogues()
    rng = random.Random(SEED)

    system = _system_prompt(tokenizer, source)
    questions = _questions(tokenizer, source)
    b = [
        _request(
            tokenizer,
            f"b-{i:03d}",
            [{"role": "system", "content": system}, {"role": "user", "content": next(questions)}],
            rng,
        )
        for i in range(COUNT_B)
    ]

    c: list[WorkloadRequest] = []
    for i in range(COUNT_C):
        content = _long_prompt(tokenizer, source) if i == LONG_AT else next(questions)
        c.append(_request(tokenizer, f"c-{i:03d}", [{"role": "user", "content": content}], rng))
    return _workload("B", b), _workload("C", c)


def main() -> int:
    for workload in build():
        path = OUT / f"{workload.name.lower()}.json"
        path.write_text(workload.model_dump_json(indent=1) + "\n")
        lengths = sorted(r.prompt_tokens for r in workload.requests)
        print(
            f"wrote {len(lengths)} requests to {path}: prompt tokens min {lengths[0]}, "
            f"median {lengths[len(lengths) // 2]}, max {lengths[-1]}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
