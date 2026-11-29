"""A2 on the real model: the OpenAI SDK runs a tool round trip against Qwen3, greedy, and
round 2 reads round 1's prompt from the prefix cache (decision 0044, claims ledger)."""

import json
from typing import TYPE_CHECKING

import openai
import pytest
from starlette.testclient import TestClient

from ullm.models import DEFAULT_MODEL
from ullm.server.app import ServeConfig, create_app

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

pytestmark = pytest.mark.mlx

pytest.importorskip("mlx.core")

WEATHER: openai.types.chat.ChatCompletionToolParam = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather in a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}
ASK: openai.types.chat.ChatCompletionMessageParam = {
    "role": "user",
    "content": "What is the weather in Paris?",
}
BLOCK = 16


def test_the_sdk_runs_a_tool_round_trip_on_the_real_model(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]",
) -> None:
    runner, tokenizer = mlx_loaded
    app = create_app(runner, tokenizer, ServeConfig(served_model=DEFAULT_MODEL.repo))
    with TestClient(app, base_url="http://127.0.0.1") as http:
        sdk = openai.OpenAI(
            base_url="http://127.0.0.1/v1", api_key="unused", http_client=http, max_retries=0
        )

        def ask(
            messages: list[openai.types.chat.ChatCompletionMessageParam],
        ) -> openai.types.chat.ChatCompletion:
            return sdk.chat.completions.create(
                model=DEFAULT_MODEL.repo,
                messages=messages,
                tools=[WEATHER],
                temperature=0,
                max_tokens=200,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            )

        first = ask([ASK])
        assert first.choices[0].finish_reason == "tool_calls"
        [call] = first.choices[0].message.tool_calls or []
        assert isinstance(call, openai.types.chat.ChatCompletionMessageFunctionToolCall)
        assert (call.function.name, json.loads(call.function.arguments)) == (
            "get_weather",
            {"city": "Paris"},
        )

        second = ask(
            [
                ASK,
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {
                                "name": "get_weather",
                                "arguments": call.function.arguments,
                            },
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": call.id, "content": json.dumps({"temp_c": 18})},
            ]
        )
        assert second.choices[0].finish_reason == "stop"
        assert second.choices[0].message.tool_calls is None
        assert "18" in (second.choices[0].message.content or "")

        assert first.usage is not None
        assert second.usage is not None
        details = second.usage.prompt_tokens_details
        assert details is not None
        # Every full block of round 1's prompt is a hit: the figures in the claims ledger.
        assert (first.usage.prompt_tokens, second.usage.prompt_tokens) == (159, 199)
        assert details.cached_tokens == BLOCK * (first.usage.prompt_tokens // BLOCK) == 144
        metrics = http.get("/metrics").text
        assert 'ullm_tool_calls_total{outcome="ok"} 1.0' in metrics
