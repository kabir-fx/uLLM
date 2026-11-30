"""A3 on the real model: the OpenAI SDK asks Qwen3 for JSON and for calls, greedy, and gets
replies the schema accepts (decision 0048). Greedy Qwen3-0.6B repeats itself inside an
unbounded array, so the schema bounds it; forced to call, it may call again and again."""

import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import jsonschema
import openai
import pytest
from starlette.testclient import TestClient

from ullm.models import DEFAULT_MODEL
from ullm.server.app import ServeConfig, create_app
from ullm.server.grammar import Grammars

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

pytestmark = pytest.mark.mlx

pytest.importorskip("mlx.core")

PERSON = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "born": {"type": "integer"},
        "fields": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
    },
    "required": ["name", "born", "fields"],
    "additionalProperties": False,
}
FORMAT: Any = {"type": "json_schema", "json_schema": {"name": "person", "schema": PERSON}}
ADA: openai.types.chat.ChatCompletionMessageParam = {
    "role": "user",
    "content": "Describe Ada Lovelace.",
}


def _tool(name: str, description: str, argument: str) -> openai.types.chat.ChatCompletionToolParam:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {argument: {"type": "string"}},
                "required": [argument],
            },
        },
    }


WEATHER = _tool("get_weather", "Get the current weather in a city.", "city")
TIME = _tool("get_time", "Get the current time in a time zone.", "zone")


@pytest.fixture(scope="module")
def sdk(mlx_loaded: "tuple[MLXRunner, MLXTokenizer]") -> Iterator[openai.OpenAI]:
    runner, tokenizer = mlx_loaded
    info = runner.info()
    grammars = Grammars.from_json(tokenizer.tokenizer_json(), info.vocab_size, info.eos_token_ids)
    app = create_app(
        runner, tokenizer, ServeConfig(served_model=DEFAULT_MODEL.repo), grammars=grammars
    )
    with TestClient(app, base_url="http://127.0.0.1") as http:
        yield openai.OpenAI(
            base_url="http://127.0.0.1/v1", api_key="unused", http_client=http, max_retries=0
        )


def _ask(sdk: openai.OpenAI, **fields: Any) -> openai.types.chat.ChatCompletion:
    fields = {"messages": [ADA], "temperature": 0, "max_tokens": 200, **fields}
    reply: openai.types.chat.ChatCompletion = sdk.chat.completions.create(
        model=DEFAULT_MODEL.repo, **fields
    )
    return reply


@pytest.mark.parametrize("thinking", [True, False], ids=["thinking", "no-thinking"])
def test_a_json_schema_reply_is_json_the_schema_accepts(sdk: openai.OpenAI, thinking: bool) -> None:
    """With thinking on, the grammar still starts at the first token, so no <think> block."""
    reply = _ask(
        sdk,
        response_format=FORMAT,
        extra_body={"chat_template_kwargs": {"enable_thinking": thinking}},
    )
    assert reply.choices[0].finish_reason == "stop"
    content = reply.choices[0].message.content or ""
    jsonschema.validate(json.loads(content), PERSON)
    assert content == json.dumps(json.loads(content))  # one spelling: json.dumps's


def test_a_streamed_json_schema_reply_is_the_same_json(sdk: openai.OpenAI) -> None:
    whole = _ask(sdk, response_format=FORMAT).choices[0].message.content
    stream = sdk.chat.completions.create(
        model=DEFAULT_MODEL.repo,
        messages=[ADA],
        temperature=0,
        max_tokens=200,
        response_format=FORMAT,
        stream=True,
    )
    assert "".join(c.choices[0].delta.content or "" for c in stream if c.choices) == whole


def test_json_object_gives_one_object(sdk: openai.OpenAI) -> None:
    reply = _ask(
        sdk,
        response_format={"type": "json_object"},
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )
    assert isinstance(json.loads(reply.choices[0].message.content or ""), dict)


def test_required_makes_the_model_call_a_tool_it_would_not_call(sdk: openai.OpenAI) -> None:
    hello: openai.types.chat.ChatCompletionMessageParam = {"role": "user", "content": "Hello!"}
    free = _ask(sdk, messages=[hello], tools=[WEATHER, TIME])
    assert free.choices[0].finish_reason == "stop"
    forced = _ask(sdk, messages=[hello], tools=[WEATHER, TIME], tool_choice="required")
    calls = forced.choices[0].message.tool_calls or []
    assert calls
    for call in calls:
        assert isinstance(call, openai.types.chat.ChatCompletionMessageFunctionToolCall)
        assert call.function.name in {"get_weather", "get_time"}
        assert isinstance(json.loads(call.function.arguments), dict)


def test_a_named_tool_is_the_one_called(sdk: openai.OpenAI) -> None:
    ask: openai.types.chat.ChatCompletionMessageParam = {
        "role": "user",
        "content": "What is the weather in Paris?",
    }
    reply = _ask(
        sdk,
        messages=[ask],
        tools=[WEATHER, TIME],
        tool_choice={"type": "function", "function": {"name": "get_time"}},
    )
    assert reply.choices[0].finish_reason == "tool_calls"
    [call] = reply.choices[0].message.tool_calls or []
    assert isinstance(call, openai.types.chat.ChatCompletionMessageFunctionToolCall)
    assert call.function.name == "get_time"
    assert set(json.loads(call.function.arguments)) == {"zone"}
