"""C1 request validation and error mapping (decision 0003)."""

from typing import Any

import pytest
from pydantic import ValidationError

from ullm.server.grammar import JsonSchema, Structured, ToolCalls
from ullm.server.schemas import MAX_STOP_CHARS, ApiError, ChatCompletionRequest, Usage

MODEL = "mlx-community/Qwen3-0.6B-bf16"


def request(**fields: Any) -> dict[str, Any]:
    return {"model": MODEL, "messages": [{"role": "user", "content": "hi"}], **fields}


def rejected(body: dict[str, Any]) -> ApiError:
    with pytest.raises(ValidationError) as info:
        ChatCompletionRequest.model_validate(body)
    return ApiError.from_validation(info.value)


def test_minimal_request_gets_openai_defaults() -> None:
    req = ChatCompletionRequest.model_validate(request())
    assert (req.stream, req.temperature, req.top_p, req.top_k) == (False, 1.0, 1.0, 0)
    assert req.stop == ()
    assert req.output_limit is None
    assert req.include_usage is False
    assert req.ignored_fields == []


def test_null_means_default_for_sampling_fields() -> None:
    req = ChatCompletionRequest.model_validate(
        request(temperature=None, top_p=None, top_k=None, stream=None)
    )
    assert (req.stream, req.temperature, req.top_p, req.top_k) == (False, 1.0, 1.0, 0)


def test_developer_role_reaches_the_template_as_system() -> None:
    req = ChatCompletionRequest.model_validate(
        request(messages=[{"role": "developer", "content": "be brief"}])
    )
    assert req.messages[0].template() == {"role": "system", "content": "be brief"}


def test_text_parts_are_joined_with_newlines() -> None:
    parts = [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]
    req = ChatCompletionRequest.model_validate(
        request(messages=[{"role": "user", "content": parts}])
    )
    assert req.messages[0].template()["content"] == "a\nb"


def test_image_part_is_unsupported_and_named() -> None:
    parts = [{"type": "text", "text": "a"}, {"type": "image_url", "image_url": {"url": "x"}}]
    err = rejected(request(messages=[{"role": "user", "content": parts}]))
    assert (err.status, err.code, err.param) == (400, "unsupported_value", "messages.0.content")
    assert "image_url" in err.message


WEATHER = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "The weather in a city.",
        "parameters": {"type": "object", "required": ["city"]},
        "strict": False,
    },
}
CALL = {
    "id": "call_r1-1_0",
    "type": "function",
    "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'},
}


def test_tools_give_specs_for_the_parser_and_a_list_for_the_template() -> None:
    req = ChatCompletionRequest.model_validate(request(tools=[WEATHER, _tool("now")]))
    assert req.tool_specs == {"get_weather": frozenset({"city"}), "now": frozenset()}
    assert req.template_tools == [
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "The weather in a city.",
                "parameters": {"type": "object", "required": ["city"]},
            },
        },
        {"type": "function", "function": {"name": "now", "parameters": {}}},
    ]


def test_no_tools_or_tool_choice_none_offers_the_model_nothing() -> None:
    for req in (
        ChatCompletionRequest.model_validate(request()),
        ChatCompletionRequest.model_validate(request(tools=[])),
        ChatCompletionRequest.model_validate(request(tools=None)),
        ChatCompletionRequest.model_validate(request(tools=[WEATHER], tool_choice="none")),
    ):
        assert (req.tool_specs, req.template_tools) == (None, [])


def test_tool_choice_auto_offers_the_tools() -> None:
    req = ChatCompletionRequest.model_validate(request(tools=[WEATHER], tool_choice="auto"))
    assert req.tool_specs == {"get_weather": frozenset({"city"})}


def test_a_call_and_its_result_reach_the_template_in_hugging_faces_shape() -> None:
    history = [
        {"role": "user", "content": "Weather in Paris?"},
        {"role": "assistant", "content": None, "tool_calls": [CALL]},
        {"role": "tool", "tool_call_id": "call_r1-1_0", "content": '{"temp_c": 18}'},
    ]
    req = ChatCompletionRequest.model_validate(request(messages=history, tools=[WEATHER]))
    assert [m.template() for m in req.messages] == [
        {"role": "user", "content": "Weather in Paris?"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": {"city": "Paris"}},
                }
            ],
        },
        {"role": "tool", "content": '{"temp_c": 18}'},
    ]


def _tool(name: str, **function: Any) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, **function}}


@pytest.mark.parametrize(
    ("fields", "code", "param"),
    [
        (
            {"tools": [WEATHER], "tool_choice": {"type": "function", "function": {"name": "f"}}},
            "invalid_value",
            "tool_choice",
        ),
        ({"tools": [WEATHER], "tool_choice": {"type": "function"}}, "invalid_value", None),
        ({"tools": [WEATHER], "tool_choice": "any"}, "invalid_value", None),
        ({"tool_choice": "auto"}, "invalid_value", "tool_choice"),
        ({"tool_choice": "required"}, "invalid_value", "tool_choice"),
        ({"tools": [], "tool_choice": "none"}, "invalid_value", "tool_choice"),
        ({"tools": [WEATHER], "parallel_tool_calls": False}, "unsupported_parameter", None),
        ({"tools": [_tool("f", strict=True)]}, "unsupported_value", "tools"),
        (
            {"tools": [_tool("f", strict=True)], "tool_choice": "auto"},
            "unsupported_value",
            "tools",
        ),
        ({"tools": [_tool("f"), _tool("f")]}, "invalid_value", "tools"),
        ({"tools": [_tool("a b")]}, "invalid_value", "tools"),
        ({"tools": [_tool("x" * 65)]}, "invalid_value", "tools"),
        ({"tools": [_tool("")]}, "invalid_value", "tools"),
        ({"tools": [_tool(f"f{i}") for i in range(129)]}, "invalid_value", "tools"),
        ({"tools": [_tool("f", parameters={"required": "x"})]}, "invalid_value", "tools"),
        ({"tools": [{"type": "retrieval", "function": {"name": "f"}}]}, "invalid_value", None),
    ],
    ids=[
        "named-not-offered",
        "named-without-function",
        "unknown-choice",
        "choice-without-tools",
        "required-without-tools",
        "choice-with-empty-tools",
        "serial-calls",
        "strict",
        "strict-under-auto",
        "duplicate",
        "space-in-name",
        "long-name",
        "empty-name",
        "too-many",
        "required-not-a-list",
        "not-a-function",
    ],
)
def test_tool_fields_the_server_cannot_honour_are_refused(
    fields: dict[str, Any], code: str, param: str | None
) -> None:
    err = rejected(request(**fields))
    assert (err.status, err.code) == (400, code)
    if param is not None:
        assert err.param == param


def test_128_tools_are_accepted() -> None:
    ChatCompletionRequest.model_validate(request(tools=[_tool(f"f{i}") for i in range(128)]))


def _history_call(arguments: str) -> dict[str, Any]:
    function = {"name": "f", "arguments": arguments}
    return {"role": "assistant", "content": None, "tool_calls": [{**CALL, "function": function}]}


@pytest.mark.parametrize(
    "message",
    [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{**CALL, "function": {"name": "f", "arguments": "[1]"}}],
        },
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{**CALL, "function": {"name": "f", "arguments": "{"}}],
        },
        _history_call('{"x": NaN}'),
        _history_call('{"x": 1e400}'),
        _history_call('{"a": ' * 1000 + "1" + "}" * 1000),
        {"role": "assistant", "content": None},
        {"role": "assistant"},
        {"role": "tool", "content": "42"},
        {"role": "function", "content": "42"},
    ],
    ids=[
        "arguments-not-an-object",
        "arguments-not-json",
        "nan",
        "overflow",
        "deep",
        "null-content",
        "no-content",
        "tool-without-id",
        "unknown-role",
    ],
)
def test_a_malformed_history_message_is_refused(message: dict[str, Any]) -> None:
    err = rejected(request(messages=[{"role": "user", "content": "hi"}, message]))
    assert (err.status, err.code) == (400, "invalid_value")
    assert err.param is not None
    assert err.param.startswith("messages")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("n", 2),
        ("logprobs", True),
        ("top_logprobs", 3),
        ("presence_penalty", 0.5),
        ("frequency_penalty", -1.0),
        ("logit_bias", {"42": 5}),
    ],
)
def test_output_changing_fields_are_rejected_not_ignored(field: str, value: Any) -> None:
    err = rejected(request(**{field: value}))
    assert (err.status, err.code, err.param) == (400, "unsupported_parameter", field)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("n", 1),
        ("logprobs", False),
        ("presence_penalty", 0),
        ("frequency_penalty", 0.0),
        ("logit_bias", {}),
        ("tools", []),
        ("parallel_tool_calls", True),
        ("response_format", {"type": "text"}),
        ("n", None),
    ],
)
def test_no_op_values_of_unsupported_fields_are_accepted(field: str, value: Any) -> None:
    ChatCompletionRequest.model_validate(request(**{field: value}))


def test_unknown_fields_are_ignored_and_reported() -> None:
    req = ChatCompletionRequest.model_validate(request(metadata={"k": "v"}, user="u1"))
    assert req.ignored_fields == ["metadata", "user"]


def test_stream_options_need_stream() -> None:
    err = rejected(request(stream_options={"include_usage": True}))
    assert (err.code, err.param) == ("invalid_value", "stream_options")
    req = ChatCompletionRequest.model_validate(
        request(stream=True, stream_options={"include_usage": True})
    )
    assert req.include_usage


def test_output_limit_from_either_field_and_conflicts_rejected() -> None:
    assert ChatCompletionRequest.model_validate(request(max_tokens=7)).output_limit == 7
    assert ChatCompletionRequest.model_validate(request(max_completion_tokens=9)).output_limit == 9
    both = request(max_tokens=5, max_completion_tokens=5)
    assert ChatCompletionRequest.model_validate(both).output_limit == 5
    err = rejected(request(max_tokens=5, max_completion_tokens=6))
    assert (err.code, err.param) == ("invalid_value", "max_tokens")
    assert rejected(request(max_tokens=0)).param == "max_tokens"


def test_stop_normalised_and_bounded() -> None:
    assert ChatCompletionRequest.model_validate(request(stop="\n\n")).stop == ("\n\n",)
    assert ChatCompletionRequest.model_validate(request(stop=["a", "b"])).stop == ("a", "b")
    assert rejected(request(stop=["a", "b", "c", "d", "e"])).param == "stop"
    assert rejected(request(stop=[""])).param == "stop"


def test_each_stop_string_is_bounded_in_length() -> None:
    longest = "x" * MAX_STOP_CHARS
    assert ChatCompletionRequest.model_validate(request(stop=[longest])).stop == (longest,)
    err = rejected(request(stop=["ok", longest + "x"]))
    assert (err.status, err.code, err.param) == (400, "invalid_value", "stop")


def test_chat_template_kwargs_take_only_enable_thinking() -> None:
    req = ChatCompletionRequest.model_validate(
        request(chat_template_kwargs={"enable_thinking": False})
    )
    assert req.chat_template_kwargs == {"enable_thinking": False}
    for key in ("tools", "documents", "add_generation_prompt"):
        err = rejected(request(chat_template_kwargs={key: []}))
        assert (err.status, err.code, err.param) == (
            400,
            "unsupported_parameter",
            "chat_template_kwargs",
        )
        assert key in err.message
    err = rejected(request(chat_template_kwargs={"enable_thinking": "no"}))
    assert (err.code, err.param) == ("invalid_value", "chat_template_kwargs.enable_thinking")


@pytest.mark.parametrize(
    ("field", "value"),
    [("temperature", 2.5), ("temperature", -0.1), ("top_p", 0.0), ("top_p", 1.5), ("top_k", -1)],
)
def test_sampling_ranges(field: str, value: float) -> None:
    err = rejected(request(**{field: value}))
    assert (err.code, err.param) == ("invalid_value", field)


def test_messages_required_and_non_empty() -> None:
    assert rejected(request(messages=[])).param == "messages"
    assert rejected({"model": MODEL}).param == "messages"


def test_user_text_cannot_break_error_formatting() -> None:
    err = rejected(request(messages=[{"role": "user", "content": [{"type": "{oops}"}]}]))
    assert "{oops}" in err.message


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (400, "invalid_request_error"),
        (401, "authentication_error"),
        (404, "invalid_request_error"),
        (429, "rate_limit_error"),
        (503, "server_error"),
    ],
)
def test_error_body_shape(status: int, error_type: str) -> None:
    body = ApiError(status, "queue_full", "busy", retry_after_s=1).body().model_dump()
    assert body == {
        "error": {"message": "busy", "type": error_type, "param": None, "code": "queue_full"}
    }


def test_unknown_status_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="418"):
        ApiError(418, "invalid_value", "teapot")


def test_usage_totals_are_derived() -> None:
    usage = Usage.of(prompt_tokens=14, completion_tokens=8, cached_tokens=4)
    assert usage.total_tokens == 22
    assert usage.prompt_tokens_details.cached_tokens == 4


def test_cache_salt_is_a_known_field_that_defaults_to_the_shared_namespace() -> None:
    assert ChatCompletionRequest.model_validate(request()).cache_salt is None
    assert ChatCompletionRequest.model_validate(request(cache_salt=None)).cache_salt is None
    req = ChatCompletionRequest.model_validate(request(cache_salt="tenant-a"))
    assert (req.cache_salt, req.ignored_fields) == ("tenant-a", [])
    assert ChatCompletionRequest.model_validate(request(cache_salt="x" * 256)).cache_salt


@pytest.mark.parametrize(
    "salt", ["", "x" * 257, 7, ["a"]], ids=["empty", "257 chars", "int", "list"]
)
def test_an_empty_overlong_or_non_string_cache_salt_is_rejected(salt: Any) -> None:
    err = rejected(request(cache_salt=salt))
    assert (err.status, err.code, err.param) == (400, "invalid_value", "cache_salt")


# --- structured output (decision 0048) ---------------------------------------------

TIME = _tool("get_time", parameters={"type": "object", "properties": {"zone": {}}})
PERSON = {"type": "object", "properties": {"name": {"type": "string"}}}


def _parsed(**fields: Any) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(request(**fields))


def test_a_request_without_structured_output_has_no_grammar() -> None:
    for req in (
        _parsed(),
        _parsed(response_format={"type": "text"}),
        _parsed(tools=[WEATHER]),
        _parsed(tools=[WEATHER], tool_choice="none"),
    ):
        assert req.structured is None


def test_json_object_is_the_schema_of_any_object() -> None:
    req = _parsed(response_format={"type": "json_object"})
    assert req.structured == Structured("json_object", JsonSchema({"type": "object"}))


def test_json_schema_carries_the_clients_schema() -> None:
    req = _parsed(
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "person", "schema": PERSON, "strict": True},
        }
    )
    assert req.structured == Structured("json_schema", JsonSchema(PERSON))


def test_json_schema_without_a_schema_allows_any_json() -> None:
    req = _parsed(response_format={"type": "json_schema", "json_schema": {"name": "any"}})
    assert req.structured == Structured("json_schema", JsonSchema({}))


def test_json_with_tools_offered_only_under_none() -> None:
    req = _parsed(response_format={"type": "json_object"}, tools=[WEATHER], tool_choice="none")
    assert req.structured == Structured("json_object", JsonSchema({"type": "object"}))


def test_required_allows_calls_of_every_offered_tool() -> None:
    req = _parsed(tools=[WEATHER, TIME], tool_choice="required")
    assert req.structured == Structured(
        "tool_required",
        ToolCalls(
            {
                "get_weather": {"type": "object", "required": ["city"]},
                "get_time": {"type": "object", "properties": {"zone": {}}},
            }
        ),
    )
    assert req.tool_specs is not None


def test_a_named_tool_allows_that_tool_once() -> None:
    req = _parsed(
        tools=[WEATHER, TIME], tool_choice={"type": "function", "function": {"name": "get_time"}}
    )
    assert req.structured is not None
    assert req.structured.kind == "tool_named"
    assert isinstance(req.structured.spec, ToolCalls)
    assert req.structured.spec.only == "get_time"
    assert [t["function"]["name"] for t in req.template_tools] == ["get_weather", "get_time"]


@pytest.mark.parametrize(
    "choice", ["required", {"type": "function", "function": {"name": "f"}}], ids=repr
)
def test_strict_tools_are_accepted_where_their_schema_is_enforced(choice: Any) -> None:
    req = _parsed(tools=[_tool("f", strict=True)], tool_choice=choice)
    assert req.structured is not None
    assert isinstance(req.structured.spec, ToolCalls)
    assert "strict" not in req.template_tools[0]["function"]


@pytest.mark.parametrize(
    ("fields", "code", "param"),
    [
        ({"response_format": {"type": "xml"}}, "invalid_value", None),
        ({"response_format": {"type": "json_schema"}}, "invalid_value", None),
        (
            {"response_format": {"type": "json_schema", "json_schema": {"name": "a b"}}},
            "invalid_value",
            "response_format",
        ),
        (
            {"response_format": {"type": "json_schema", "json_schema": {"schema": {}}}},
            "invalid_value",
            None,
        ),
        (
            {"response_format": {"type": "json_object"}, "tools": [WEATHER]},
            "unsupported_value",
            "response_format",
        ),
        (
            {
                "response_format": {"type": "json_object"},
                "tools": [WEATHER],
                "tool_choice": "required",
            },
            "unsupported_value",
            "response_format",
        ),
    ],
    ids=[
        "unknown-type",
        "schema-without-json-schema",
        "bad-name",
        "no-name",
        "json-with-tools-under-auto",
        "json-with-required",
    ],
)
def test_structured_output_the_server_cannot_honour_is_refused(
    fields: dict[str, Any], code: str, param: str | None
) -> None:
    err = rejected(request(**fields))
    assert (err.status, err.code) == (400, code)
    if param is not None:
        assert err.param == param
