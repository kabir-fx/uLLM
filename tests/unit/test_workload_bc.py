"""B2: the committed workloads B, B's session file and C have the shapes the catalog sets,
and on the pinned tokenizer every prompt renders to its stored length, sanitized or not
(decisions 0041, 0042). B's multi-prefix file spreads B's shape over 8 system prompts
(decision 0054)."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from bench.make_workload_a import same_unsanitized
from bench.make_workload_bc import (
    COUNT_B,
    COUNT_B_MULTI,
    COUNT_B_SESSION,
    COUNT_C,
    LONG_AT,
    LONG_PROMPT,
    PREFIXES,
    SHORT_PROMPT,
    SYSTEM_PROMPT,
)
from bench.schema import Workload, WorkloadRequest, load_workload

from ullm.runner.base import TemplateMessage

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

WORKLOADS = Path(__file__).resolve().parents[2] / "bench" / "workloads"
B = load_workload(WORKLOADS / "b.json")
B_SESSION = load_workload(WORKLOADS / "b-session.json")
C = load_workload(WORKLOADS / "c.json")
B_MULTI = load_workload(WORKLOADS / "b-multi.json")


def _messages(r: WorkloadRequest) -> list[TemplateMessage]:
    return [{"role": m.role, "content": m.content} for m in r.messages]


def test_workload_b_shares_one_system_prompt_of_2k_to_4k_tokens() -> None:
    assert len(B.requests) == COUNT_B
    assert len({r.id for r in B.requests}) == COUNT_B
    assert len({r.messages[0] for r in B.requests}) == 1
    assert all([m.role for m in r.messages] == ["system", "user"] for r in B.requests)
    assert len({r.messages[1].content for r in B.requests}) == COUNT_B
    assert SYSTEM_PROMPT[0] >= 2000
    assert SYSTEM_PROMPT[1] <= 4000
    assert all(
        SYSTEM_PROMPT[0] < r.prompt_tokens <= SYSTEM_PROMPT[1] + SHORT_PROMPT[1] for r in B.requests
    )
    assert all(50 <= r.max_tokens <= 300 for r in B.requests)


def test_bs_session_file_shares_bs_system_prompt_with_questions_used_nowhere_else() -> None:
    requests = B_SESSION.requests
    assert len(requests) == COUNT_B_SESSION
    assert {r.messages[0] for r in requests} == {B.requests[0].messages[0]}
    assert all([m.role for m in r.messages] == ["system", "user"] for r in requests)
    elsewhere = {r.messages[-1].content for r in (*B.requests, *C.requests)}
    questions = [r.messages[1].content for r in requests]
    assert len(set(questions)) == COUNT_B_SESSION
    assert not set(questions) & elsewhere
    assert not {r.id for r in requests} & {r.id for r in B.requests}
    assert all(
        SYSTEM_PROMPT[0] < r.prompt_tokens <= SYSTEM_PROMPT[1] + SHORT_PROMPT[1] for r in requests
    )
    assert all(50 <= r.max_tokens <= 300 for r in requests)


def test_bs_multi_prefix_file_spreads_its_questions_evenly_over_new_system_prompts() -> None:
    requests = B_MULTI.requests
    assert len(requests) == COUNT_B_MULTI
    assert all([m.role for m in r.messages] == ["system", "user"] for r in requests)
    systems = [r.messages[0] for r in requests]
    assert sorted(systems.count(m) for m in set(systems)) == [COUNT_B_MULTI // PREFIXES] * PREFIXES
    assert B.requests[0].messages[0] not in systems
    elsewhere = {r.messages[-1].content for r in (*B.requests, *B_SESSION.requests, *C.requests)}
    questions = [r.messages[1].content for r in requests]
    assert len(set(questions)) == COUNT_B_MULTI
    assert not set(questions) & elsewhere
    ids = {r.id for r in requests}
    assert len(ids) == COUNT_B_MULTI
    assert not ids & {r.id for r in (*B.requests, *B_SESSION.requests)}
    assert all(
        SYSTEM_PROMPT[0] < r.prompt_tokens <= SYSTEM_PROMPT[1] + SHORT_PROMPT[1] for r in requests
    )
    assert all(50 <= r.max_tokens <= 300 for r in requests)


def test_bs_multi_prefix_order_is_not_a_cycle() -> None:
    systems = [r.messages[0] for r in B_MULTI.requests]
    assert any(systems[i] != systems[i + PREFIXES] for i in range(len(systems) - PREFIXES))
    assert any(systems[i] != systems[i + 2] for i in range(len(systems) - 2))


def test_workload_c_has_one_8k_prompt_among_short_chats() -> None:
    assert len(C.requests) == COUNT_C
    assert len({r.id for r in C.requests}) == COUNT_C
    long = [i for i, r in enumerate(C.requests) if r.prompt_tokens > SHORT_PROMPT[1]]
    assert long == [LONG_AT]
    assert LONG_PROMPT[0] <= C.requests[LONG_AT].prompt_tokens <= LONG_PROMPT[1]
    short = [r for i, r in enumerate(C.requests) if i != LONG_AT]
    assert all(SHORT_PROMPT[0] <= r.prompt_tokens <= SHORT_PROMPT[1] for r in short)
    assert all([m.role for m in r.messages] == ["user"] for r in C.requests)
    assert all(50 <= r.max_tokens <= 300 for r in C.requests)


@pytest.mark.parametrize(
    "workload", [B, B_SESSION, B_MULTI, C], ids=["B", "B session", "B multi-prefix", "C"]
)
def test_b_and_c_are_seeded_ultrachat_with_thinking_off(workload: Workload) -> None:
    assert workload.source.dataset == "stingning/ultrachat"
    assert workload.chat_template_kwargs == {"enable_thinking": False}


@pytest.mark.mlx
@pytest.mark.parametrize(
    "workload", [B, B_SESSION, B_MULTI, C], ids=["B", "B session", "B multi-prefix", "C"]
)
def test_every_prompt_renders_to_its_stored_length_sanitized_or_not(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]", workload: Workload
) -> None:
    _, tokenizer = mlx_loaded
    for r in workload.requests:
        messages = _messages(r)
        assert (
            len(tokenizer.render(messages, workload.chat_template_kwargs, tools=()))
            == r.prompt_tokens
        )
        assert same_unsanitized(tokenizer, messages), r.id


@pytest.mark.mlx
def test_bs_system_prompts_alone_render_within_their_bounds(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]",
) -> None:
    _, tokenizer = mlx_loaded
    for r in (B.requests[0], *B_MULTI.requests):
        system = _messages(r)[:1]
        n = len(tokenizer.render(system, B.chat_template_kwargs, tools=()))
        assert SYSTEM_PROMPT[0] <= n <= SYSTEM_PROMPT[1]
