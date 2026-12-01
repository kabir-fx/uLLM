"""Decision 0051: the converter turns a router trace into workload D, finding each agent
session and its turns, and refuses what would change the prompt unseen or leak a home path."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from bench.make_workload_d import TraceError, convert, count_prompt
from bench.schema import Capture, TraceWorkload, load_any

from ullm.runner.fake_runner import FakeTokenizer

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

CAPTURE = Capture(agent="opencode", model="m", commit="c", tasks=("t",), script="s")
TOOLS = [{"type": "function", "function": {"name": "ls", "parameters": {"type": "object"}}}]
SYSTEM_1 = {"role": "system", "content": "you are agent one"}
SYSTEM_2 = {"role": "system", "content": [{"type": "text", "text": "you write titles"}]}
USER = {"role": "user", "content": "list the files"}
CALL = {
    "role": "assistant",
    "content": None,
    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "ls", "arguments": "{}"}}],
}
RESULT = {"role": "tool", "tool_call_id": "c1", "content": "README.md"}
SAMPLING = {
    "model": "qwen3-8b",
    "stream": True,
    "stream_options": {"include_usage": True},
    "temperature": 0.6,
    "max_tokens": 32000,
}


def _line(offset_ms: float, body: Mapping[str, object]) -> str:
    return json.dumps({"offset_ms": offset_ms, "body": body})


def _convert(*lines: str, forbidden: tuple[str, ...] = ("/Users/someone",)) -> object:
    return convert(lines, CAPTURE, FakeTokenizer(), forbidden=forbidden)


def test_sessions_and_turns_are_found_from_the_message_chain_in_arrival_order() -> None:
    turn_1 = {**SAMPLING, "messages": [SYSTEM_1, USER], "tools": TOOLS, "tool_choice": "auto"}
    turn_2 = {**turn_1, "messages": [SYSTEM_1, USER, CALL, RESULT]}
    title = {**SAMPLING, "messages": [SYSTEM_2, USER]}
    workload = convert(
        [_line(2500.0, turn_2), _line(1000.0, turn_1), _line(1200.5, title)],
        CAPTURE,
        FakeTokenizer(),
        forbidden=("/Users/someone",),
    )
    assert [(r.id, r.session, r.turn, r.offset_s) for r in workload.requests] == [
        ("d-s1-t1", 1, 1, 0.0),
        ("d-s2-t1", 2, 1, 0.2005),
        ("d-s1-t2", 1, 2, 1.5),
    ]
    first, _, second = workload.requests
    assert second.messages == (SYSTEM_1, USER, CALL, RESULT)
    assert second.tools == tuple(TOOLS)
    assert second.tool_choice == "auto"
    assert all(r.max_tokens == 256 for r in workload.requests)
    assert second.prompt_tokens > first.prompt_tokens
    assert workload.capture == CAPTURE
    assert workload.chat_template_kwargs == {"enable_thinking": False}


def test_a_turn_continues_the_session_with_the_longest_matching_history() -> None:
    a = {"messages": [SYSTEM_1, USER]}
    b = {"messages": [SYSTEM_1, USER, CALL, RESULT]}
    c = {"messages": [SYSTEM_1, USER, CALL, RESULT, {"role": "user", "content": "more"}]}
    workload = convert(
        [_line(0, a), _line(1, a), _line(2, b), _line(3, c)],
        CAPTURE,
        FakeTokenizer(),
        forbidden=(),
    )
    assert [(r.session, r.turn) for r in workload.requests] == [(1, 1), (2, 1), (1, 2), (1, 3)]


def test_a_field_that_is_neither_kept_nor_replaced_is_refused_with_its_line() -> None:
    with pytest.raises(TraceError, match=r"line 2: .*'response_format'"):
        _convert(
            _line(0, {"messages": [USER]}),
            _line(1, {"messages": [USER], "response_format": {"type": "json_object"}}),
        )


def test_a_line_that_is_not_a_trace_line_is_refused_with_its_number() -> None:
    with pytest.raises(TraceError, match="line 2"):
        _convert(_line(0, {"messages": [USER]}), '{"offset_ms": 1, "body": ')


def test_a_body_the_server_would_refuse_is_refused_with_its_line() -> None:
    with pytest.raises(TraceError, match="line 1"):
        _convert(_line(0, {"messages": [{"role": "narrator", "content": "x"}]}))


def test_a_body_holding_a_forbidden_string_is_refused_without_quoting_it() -> None:
    leak = {"role": "user", "content": "cd /Users/someone/code"}
    with pytest.raises(TraceError, match="line 1: holds a forbidden string") as e:
        _convert(_line(0, {"messages": [leak]}))
    assert "/Users/someone" not in str(e.value)


def test_an_empty_trace_is_refused() -> None:
    with pytest.raises(TraceError, match="no requests"):
        _convert()


@pytest.mark.mlx
def test_every_committed_request_renders_to_its_stored_length(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]",
) -> None:
    _, tokenizer = mlx_loaded
    workload = load_any(Path(__file__).resolve().parents[2] / "bench/workloads/d.json")
    assert isinstance(workload, TraceWorkload)
    assert workload.capture.agent == "opencode 1.19.6"
    for r in workload.requests:
        assert count_prompt(tokenizer, 0, r.prompt_fields()) == r.prompt_tokens, r.id
