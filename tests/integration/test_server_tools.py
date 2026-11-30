"""A2 over HTTP, in process: a scripted model writes tool calls, and the reply carries them as
OpenAI ``tool_calls``, streaming and not (decision 0044)."""

import json
import time
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient
from tests.prometheus import metric_totals
from tests.scripted import ScriptedRunner, ScriptedTokenizer

from ullm.runner.base import StepPlan, StepResult
from ullm.server.app import ServeConfig, create_app
from ullm.server.schemas import ErrorResponse

SERVED = "scripted-model"
CALL = '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Paris"}}\n</tool_call>'
OSLO = '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Oslo"}}\n</tool_call>'
BROKEN = '<tool_call>\n{"name": "rm", "arguments": {}}\n</tool_call>'
OPEN = '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Par'
REPLIES = {
    0: "It is 18 degrees in Paris.",
    1: CALL,
    2: "Let me check.\n" + CALL,
    3: BROKEN,
    4: CALL + "\n" + OSLO,
    5: OPEN,
    6: CALL + " and more",
}
WEATHER = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}


class Served:
    def __init__(self) -> None:
        self.tokenizer = ScriptedTokenizer()
        app = create_app(ScriptedRunner(REPLIES), self.tokenizer, ServeConfig(served_model=SERVED))
        self.http = TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture
def served() -> Iterator[Served]:
    s = Served()
    with s.http:
        yield s


def body(seed: int, **fields: Any) -> dict[str, Any]:
    return {
        "model": SERVED,
        "messages": [{"role": "user", "content": "Weather in Paris?"}],
        "tools": [WEATHER],
        "seed": seed,
        "max_tokens": 200,
        **fields,
    }


def reply(served: Served, request: dict[str, Any]) -> dict[str, Any]:
    response = served.http.post("/v1/chat/completions", json=request)
    assert response.status_code == 200, response.text
    choice: dict[str, Any] = response.json()["choices"][0]
    return choice


def events(served: Served, request: dict[str, Any]) -> list[dict[str, Any]]:
    with served.http.stream("POST", "/v1/chat/completions", json={**request, "stream": True}) as r:
        payloads = [
            line.removeprefix("data: ") for line in r.iter_lines() if line.startswith("data: ")
        ]
    assert payloads[-1] == "[DONE]"
    return [json.loads(p) for p in payloads[:-1]]


def streamed(chunks: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], str]:
    """The content, the tool_calls deltas and the finish reason a stream carried."""
    deltas = [c["choices"][0]["delta"] for c in chunks]
    content = "".join(d.get("content", "") for d in deltas)
    calls = [call for d in deltas for call in d.get("tool_calls", [])]
    return content, calls, chunks[-1]["choices"][0]["finish_reason"]


def tool_counts(served: Served) -> dict[str, float]:
    text = served.http.get("/metrics").text
    counts = {}
    for line in text.splitlines():
        if line.startswith("ullm_tool_calls_total{"):
            outcome = line.split('outcome="')[1].split('"')[0]
            counts[outcome] = float(line.split()[-1])
    return counts


def test_a_call_comes_back_as_tool_calls_with_no_content(served: Served) -> None:
    choice = reply(served, body(1))
    assert choice["finish_reason"] == "tool_calls"
    message = choice["message"]
    assert message["content"] is None
    [call] = message["tool_calls"]
    assert call["id"].startswith("call_")
    assert (call["type"], call["function"]) == (
        "function",
        {"name": "get_weather", "arguments": '{"city": "Paris"}'},
    )


class _SlowScripted(ScriptedRunner):
    def execute(self, plan: StepPlan) -> StepResult:
        time.sleep(0.005)
        return super().execute(plan)


@pytest.mark.parametrize(("seed", "quiet"), [(1, True), (0, False)])
def test_a_call_being_written_gets_keepalives_and_a_text_reply_none(seed: int, quiet: bool) -> None:
    # The parser holds a call back until it closes, so the client hears nothing while the model
    # writes it. The engine is making progress, so the router must not cut it (decision 0045).
    # CALL is 80 tokens at 5 ms or more each: over 400 ms with nothing sent, keepalive 50 ms.
    config = ServeConfig(served_model=SERVED, reply_keepalive_s=0.05)
    app = create_app(_SlowScripted(REPLIES), ScriptedTokenizer(), config)
    with (
        TestClient(app, base_url="http://127.0.0.1") as http,
        http.stream("POST", "/v1/chat/completions", json={**body(seed), "stream": True}) as r,
    ):
        lines = [line for line in r.iter_lines() if line]
    keepalives = lines.count(": keepalive")
    assert keepalives >= 2 if quiet else keepalives == 0
    assert lines[-1] == "data: [DONE]"


def test_a_streamed_call_is_one_event_and_no_tag_reaches_the_client(served: Served) -> None:
    chunks = events(served, body(2))
    content, calls, finish = streamed(chunks)
    assert content == "Let me check."
    assert calls == [
        {
            "index": 0,
            "id": calls[0]["id"],
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'},
        }
    ]
    assert finish == "tool_calls"
    assert not any(
        "tool_call>" in json.dumps(c)
        for c in chunks
        if "tool_calls" not in c["choices"][0]["delta"]
    )


def test_both_reply_modes_give_the_same_content_and_calls(served: Served) -> None:
    for seed in REPLIES:
        choice = reply(served, body(seed))
        content, calls, finish = streamed(events(served, body(seed)))
        assert (content or None) == choice["message"]["content"], seed
        assert [c["function"] for c in calls] == [
            c["function"] for c in choice["message"].get("tool_calls", [])
        ]
        assert finish == choice["finish_reason"]


def test_two_calls_get_their_own_ids_and_indexes(served: Served) -> None:
    calls = reply(served, body(4))["message"]["tool_calls"]
    assert [json.loads(c["function"]["arguments"]) for c in calls] == [
        {"city": "Paris"},
        {"city": "Oslo"},
    ]
    assert len({c["id"] for c in calls}) == 2
    _, streamed_calls, _ = streamed(events(served, body(4)))
    assert [c["index"] for c in streamed_calls] == [0, 1]


def test_a_broken_call_reaches_the_client_as_written_and_is_counted(served: Served) -> None:
    choice = reply(served, body(3))
    assert (choice["message"]["content"], choice["finish_reason"]) == (BROKEN, "stop")
    assert "tool_calls" not in choice["message"]
    assert tool_counts(served)["unknown_tool"] == 1


def test_a_call_cut_by_max_tokens_is_content_and_counted_unclosed(served: Served) -> None:
    choice = reply(served, body(5, max_tokens=len(OPEN) - 3))
    assert choice["finish_reason"] == "length"
    assert choice["message"]["content"] == OPEN[:-3]
    choice = reply(served, body(5))
    assert (choice["message"]["content"], choice["finish_reason"]) == (OPEN, "stop")
    assert tool_counts(served)["unclosed"] == 2


def test_a_call_then_max_tokens_finishes_length_with_the_call(served: Served) -> None:
    choice = reply(served, body(6, max_tokens=len(CALL) + 4))
    assert choice["finish_reason"] == "length"
    assert choice["message"]["content"] == " and"
    assert [c["function"]["name"] for c in choice["message"]["tool_calls"]] == ["get_weather"]
    _, calls, finish = streamed(events(served, body(6, max_tokens=len(CALL) + 4)))
    assert (len(calls), finish) == (1, "length")


@pytest.mark.parametrize("offered", [True, False], ids=["tools", "no-tools"])
def test_the_last_text_rides_on_the_finish_event(served: Served, offered: bool) -> None:
    request = body(0, max_tokens=5)
    if not offered:
        del request["tools"]
    last = events(served, request)[-1]["choices"][0]
    assert (last["delta"], last["finish_reason"]) == ({"content": "s"}, "length")


def test_each_outcome_is_counted_from_zero(served: Served) -> None:
    assert tool_counts(served) == dict.fromkeys(
        ("ok", "invalid_json", "unknown_tool", "missing_argument", "unclosed"), 0.0
    )
    reply(served, body(4))
    events(served, body(1))
    assert tool_counts(served)["ok"] == 3
    totals = metric_totals(served.http.get("/metrics").text)
    assert totals["ullm_tool_calls_total"] == 3


def test_a_text_reply_with_tools_offered_is_the_text_exactly(served: Served) -> None:
    choice = reply(served, body(0))
    assert choice == {
        "index": 0,
        "message": {"role": "assistant", "content": REPLIES[0]},
        "finish_reason": "stop",
        "logprobs": None,
    }


def test_with_no_tools_call_text_is_ordinary_content(served: Served) -> None:
    request = body(1)
    del request["tools"]
    choice = reply(served, request)
    assert choice["message"] == {"role": "assistant", "content": CALL}
    assert choice["finish_reason"] == "stop"
    assert sum(tool_counts(served).values()) == 0


def test_tool_choice_none_renders_the_prompt_of_a_request_with_no_tools(served: Served) -> None:
    choice = reply(served, body(1, tool_choice="none"))
    plain = body(1)
    del plain["tools"]
    reply(served, plain)
    with_tools, without = served.tokenizer.prompts
    assert with_tools == without
    assert choice["message"]["content"] == CALL
    reply(served, body(1))
    assert served.tokenizer.prompts[-1] != without


def test_round_two_sends_the_call_and_its_result_back(served: Served) -> None:
    first = reply(served, body(1))["message"]
    history = [
        {"role": "user", "content": "Weather in Paris?"},
        first,
        {"role": "tool", "tool_call_id": first["tool_calls"][0]["id"], "content": '{"temp_c": 18}'},
    ]
    second = reply(served, body(0, messages=history))
    assert (second["message"]["content"], second["finish_reason"]) == (REPLIES[0], "stop")
    prompt = bytes(t - 1 for t in served.tokenizer.prompts[-1]).decode()
    assert '"arguments": {"city": "Paris"}' in prompt
    assert prompt.endswith('tool\n{"temp_c": 18}\n')


@pytest.mark.parametrize(
    ("fields", "code", "param"),
    [
        ({"tool_choice": "required"}, "unsupported_value", "tool_choice"),
        ({"tools": [WEATHER, WEATHER]}, "invalid_value", "tools"),
        ({"parallel_tool_calls": False}, "unsupported_parameter", "parallel_tool_calls"),
        (
            {"messages": [{"role": "tool", "content": "18"}]},
            "invalid_value",
            "messages.0.tool_call_id",
        ),
    ],
    ids=["required", "duplicate", "serial", "tool-without-id"],
)
def test_refused_tool_requests_use_openais_error_format(
    served: Served, fields: dict[str, Any], code: str, param: str
) -> None:
    response = served.http.post("/v1/chat/completions", json=body(1, **fields))
    error = ErrorResponse.model_validate(response.json()).error
    assert (response.status_code, error.code, error.param) == (400, code, param)
