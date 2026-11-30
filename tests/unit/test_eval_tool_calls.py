"""Q6: what the tool-call part sends for one BFCL item, which outcome each reply gets, and how
the run's counts follow from the items (decision 0047)."""

import asyncio
import json
from typing import Any

import httpx2
import pytest
from evals.data import ToolItem, openai_tool
from evals.schema import Call, ToolCallValidity, ToolItemResult
from evals.tool_calls import ToolChoice, ask, outcome

WEATHER = openai_tool(
    {
        "name": "weather.get",
        "description": "Weather for a city.",
        "parameters": {
            "type": "dict",
            "properties": {
                "city": {"type": "string", "description": "c"},
                "days": {"type": "integer", "description": "d"},
                "unit": {"type": "string", "enum": ["c", "f"], "description": "u"},
            },
            "required": ["city"],
        },
    }
)
TIME = openai_tool(
    {
        "name": "time_now",
        "description": "The time.",
        "parameters": {"type": "dict", "properties": {}, "required": []},
    }
)
TOOLS = (WEATHER, TIME)
ITEM = ToolItem("multiple_9", ({"role": "user", "content": "Weather in Paris?"},), TOOLS)


def _call(name: str, arguments: dict[str, Any]) -> Call:
    return Call(name=name, arguments=json.dumps(arguments))


def test_calls_that_match_their_schemas_are_valid() -> None:
    calls = (_call("weather_get", {"city": "Paris", "days": 3}), _call("time_now", {}))
    assert outcome(TOOLS, calls, None) == ("valid", ())


@pytest.mark.parametrize(
    "arguments",
    [{"city": "Paris", "days": "3"}, {"city": "Paris", "unit": "k"}, {"city": 7}],
)
def test_a_call_whose_arguments_break_the_schema_is_off_schema(arguments: dict[str, Any]) -> None:
    got, errors = outcome(TOOLS, (_call("weather_get", arguments),), None)
    assert got == "off_schema"
    assert len(errors) == 1
    assert errors[0].startswith("weather_get: ")


def test_one_call_off_schema_fails_a_reply_with_a_valid_call() -> None:
    calls = (_call("time_now", {}), _call("weather_get", {"city": None}))
    assert outcome(TOOLS, calls, None)[0] == "off_schema"


@pytest.mark.parametrize("content", [None, "", "It is sunny in Paris."])
def test_a_reply_with_no_call_and_no_block_is_no_call(content: str | None) -> None:
    assert outcome(TOOLS, (), content) == ("no_call", ())


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (
            '<tool_call>\n{"name": "weather_get", "arguments": {"city": }\n</tool_call>',
            "invalid_json",
        ),
        (
            '<tool_call>\n{"name": "weather.get", "arguments": {"city": "P"}}\n</tool_call>',
            "unknown_tool",
        ),
        (
            '<tool_call>\n{"name": "weather_get", "arguments": {"days": 1}}\n</tool_call>',
            "missing_argument",
        ),
        ('Sure. <tool_call>\n{"name": "weather_get", "arguments": {"city": "Pa', "unclosed"),
    ],
)
def test_a_block_the_server_returned_as_content_is_named_by_the_parser(
    content: str, reason: str
) -> None:
    assert outcome(TOOLS, (), content) == (reason, ())


def test_a_malformed_block_beside_a_valid_call_fails_the_reply() -> None:
    calls = (_call("time_now", {}),)
    content = '<tool_call>\n{"name": "nope", "arguments": {}}\n</tool_call>'
    assert outcome(TOOLS, calls, content)[0] == "unknown_tool"


def _reply(message: dict[str, Any], finish_reason: str, completion_tokens: int = 9) -> str:
    return json.dumps(
        {
            "choices": [{"message": message, "finish_reason": finish_reason}],
            "usage": {"prompt_tokens": 80, "completion_tokens": completion_tokens},
        }
    )


def _ask(
    status: int, body: str, tool_choice: ToolChoice = "auto"
) -> tuple[ToolItemResult, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return httpx2.Response(status, text=body)

    async def main() -> ToolItemResult:
        transport = httpx2.MockTransport(handler)
        async with httpx2.AsyncClient(base_url="http://target", transport=transport) as client:
            return await ask(client, "served-model", ITEM, tool_choice)

    return asyncio.run(main()), sent


def test_ask_sends_the_items_turn_and_tools_greedy_with_thinking_off() -> None:
    call = {
        "id": "call_r1_0",
        "type": "function",
        "function": {"name": "weather_get", "arguments": '{"city": "Paris"}'},
    }
    body = _reply({"role": "assistant", "content": None, "tool_calls": [call]}, "tool_calls")

    result, [sent] = _ask(200, body)

    assert sent == {
        "model": "served-model",
        "messages": [{"role": "user", "content": "Weather in Paris?"}],
        "tools": [WEATHER, TIME],
        "max_tokens": 512,
        "temperature": 0.0,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    assert result == ToolItemResult(
        id="multiple_9",
        outcome="valid",
        calls=(Call(name="weather_get", arguments='{"city": "Paris"}'),),
        errors=(),
        finish_reason="tool_calls",
        completion_tokens=9,
        content=None,
    )


def test_ask_scores_a_reply_with_no_tool_calls_field_from_its_content() -> None:
    body = _reply({"role": "assistant", "content": "I cannot."}, "stop", 4)
    result, _ = _ask(200, body)
    assert (result.outcome, result.calls, result.content) == ("no_call", (), "I cannot.")


def test_ask_raises_on_a_failed_request() -> None:
    with pytest.raises(httpx2.HTTPStatusError):
        _ask(400, '{"error": {"message": "bad"}}')


def _result(outcome: str, tokens: int = 10) -> ToolItemResult:
    return ToolItemResult.model_validate(
        {
            "id": "x",
            "outcome": outcome,
            "calls": [],
            "errors": [],
            "finish_reason": "stop",
            "completion_tokens": tokens,
            "content": None,
        }
    )


def test_the_counts_come_from_the_items_with_every_outcome_listed() -> None:
    items = [_result("valid"), _result("valid"), _result("off_schema"), _result("unclosed", 512)]

    summary = ToolCallValidity.of(items, wall_s=4.0)

    assert summary.items == 4
    assert summary.valid == 2
    assert summary.score == 0.5
    assert summary.outcomes == {
        "valid": 2,
        "off_schema": 1,
        "no_call": 0,
        "invalid_json": 0,
        "unknown_tool": 0,
        "missing_argument": 0,
        "unclosed": 1,
    }
    assert summary.output_tokens == 542
    assert summary.wall_s == 4.0


def test_required_is_sent_and_auto_is_left_to_the_default() -> None:
    body = _reply({"role": "assistant", "content": "no"}, "stop")
    _, [auto] = _ask(200, body)
    _, [required] = _ask(200, body, "required")
    assert "tool_choice" not in auto
    assert required == auto | {"tool_choice": "required"}
