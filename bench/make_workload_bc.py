"""Workloads B, shared prefix, and C, mixed (B2), from UltraChat, sized with uLLM's tokenizer.

    uv run python -m bench.make_workload_bc    # writes b.json, c.json, b-session.json, b-multi.json

B: every request has one system prompt of about 3,000 tokens, built from UltraChat answers,
then a short UltraChat question of its own. C: short UltraChat questions, with one prompt of
about 8,000 tokens at ``LONG_AT``, built from whole UltraChat turns. Both read the dialogues
in file order, from the same pinned revision as workload A, and use no dialogue twice.
Decision 0041 has the reasons. ``b-session.json`` is B for benchmark sessions: B's system
prompt with ``COUNT_B_SESSION`` questions drawn after C's, so b.json and c.json stay as
M3-T8 recorded them (decision 0042). ``b-multi.json`` is B over ``PREFIXES`` system prompts
built as B's, drawn after everything else, for the routing benchmark (decision 0053).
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
COUNT_B_SESSION = 256  # 10 blocks of 24 at concurrency 8, as workload A gives (decision 0042)
COUNT_B_MULTI = 256  # as COUNT_B_SESSION
PREFIXES = 8  # system prompts in b-multi.json, each in COUNT_B_MULTI / PREFIXES requests
LONG_AT = 16  # after two waves at concurrency 8, so rows are decoding when it arrives
SYSTEM_PROMPT = (3000, 3500)  # B's system prompt rendered alone
SHORT_PROMPT = (20, 300)  # a question rendered alone
LONG_PROMPT = (7900, 8192)
MIN_OUTPUT, MAX_OUTPUT = 50, 300
NOTES = (
    "You are a helpful assistant. Use these notes from earlier conversations when they help.\n\n"
)
SUMMARY = "Summarize the conversations below in five bullet points.\n\n"


def _render(tokenizer: "MLXTokenizer", messages: list[TemplateMessage]) -> int:
    return len(tokenizer.render(messages, TEMPLATE_KWARGS, tools=()))


def _system_prompt(tokenizer: "MLXTokenizer", source: Iterator[list[str]]) -> str:
    """First answers, whole, until the system prompt alone renders within ``SYSTEM_PROMPT``."""
    text = NOTES
    for turns in source:
        if len(turns) < 2:
            continue
        candidate = f"{text}{turns[1].strip()}\n\n"
        n = _render(tokenizer, [{"role": "system", "content": candidate}])
        if n > SYSTEM_PROMPT[1]:
            continue
        text = candidate
        if n >= SYSTEM_PROMPT[0]:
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


def build() -> dict[str, Workload]:
    """Each workload by the stem of its file."""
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

    b_session = [
        _request(
            tokenizer,
            f"b-{COUNT_B + i:03d}",
            [{"role": "system", "content": system}, {"role": "user", "content": next(questions)}],
            rng,
        )
        for i in range(COUNT_B_SESSION)
    ]

    # Drawn last, so the three files above stay as M3-T8 and M3-T9 recorded them. A shuffled
    # order, not a cycle: 8 prompts in turn over 2 round-robin replicas would pin each prompt
    # to one replica (decision 0053).
    systems = [_system_prompt(tokenizer, source) for _ in range(PREFIXES)]
    order = [s for s in systems for _ in range(COUNT_B_MULTI // PREFIXES)]
    rng.shuffle(order)
    b_multi = [
        _request(
            tokenizer,
            f"bm-{i:03d}",
            [{"role": "system", "content": system}, {"role": "user", "content": next(questions)}],
            rng,
        )
        for i, system in enumerate(order)
    ]
    return {
        "b": _workload("B", b),
        "c": _workload("C", c),
        "b-session": _workload("B", b_session),
        "b-multi": _workload("B", b_multi),
    }


def main() -> int:
    for stem, workload in build().items():
        path = OUT / f"{stem}.json"
        path.write_text(workload.model_dump_json(indent=1) + "\n")
        lengths = sorted(r.prompt_tokens for r in workload.requests)
        print(
            f"wrote {len(lengths)} requests to {path}: prompt tokens min {lengths[0]}, "
            f"median {lengths[len(lengths) // 2]}, max {lengths[-1]}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
