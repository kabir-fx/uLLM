"""A3 over HTTP, in process and with no model: FakeRunner obeys the masks of a byte vocabulary
with Qwen3's two tool-call tokens, so replies are real JSON and real calls (decision 0048)."""

import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import jsonschema
import pytest
from llguidance import LLTokenizer, TokenizerWrapper
from starlette.testclient import TestClient
from tests.constraints import FailsOnCall
from tests.prometheus import metric_totals

from ullm.runner.base import Constraint, RunnerInfo, TemplateMessage
from ullm.runner.detokenizer import ByteDetokenizer
from ullm.runner.fake_runner import FakeRunner, FakeTokenizer, Latency
from ullm.server.app import ServeConfig, create_app
from ullm.server.grammar import Grammars, GrammarSpec
from ullm.server.schemas import ErrorResponse

SERVED = "byte-model"
# Token 0 ends a reply and token b + 1 is byte b, as in FakeTokenizer; then the two tags.
TOKEN_BYTES = (b"", *(bytes([b]) for b in range(256)), b"<tool_call>", b"</tool_call>")
INFO = RunnerInfo(
    model_id="bytes", vocab_size=len(TOKEN_BYTES), eos_token_ids=frozenset({0}), max_model_len=4096
)
NO_LATENCY = Latency(0.0, 0.0, 0.0, 0.0)


class _Vocabulary:
    """What llguidance reads of a tokenizer."""

    eos_token_id = 0
    bos_token_id = None
    tokens = (b"<|end|>", *TOKEN_BYTES[1:])
    special_token_ids = (0, 257, 258)

    def __call__(self, text: bytes) -> list[int]:
        return [b + 1 for b in text]


class _ByteTokenizer:
    """FakeTokenizer's prompts, and replies spelled as the bytes they are."""

    def render(
        self,
        messages: Sequence[TemplateMessage],
        template_kwargs: Mapping[str, object],
        *,
        tools: Sequence[Mapping[str, object]],
    ) -> tuple[int, ...]:
        return FakeTokenizer().render(messages, template_kwargs, tools=tools)

    def detokenizer(self) -> ByteDetokenizer:
        return ByteDetokenizer(TOKEN_BYTES)

    def token_bytes(self) -> tuple[bytes, ...]:
        return TOKEN_BYTES


GRAMMARS = Grammars(LLTokenizer(TokenizerWrapper(_Vocabulary())))
FLAG = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}, "tag": {"enum": ["red", "blue"]}},
    "required": ["ok", "tag"],
    "additionalProperties": False,
}
CITY = {
    "type": "object",
    "properties": {"city": {"enum": ["Paris", "Oslo"]}},
    "required": ["city"],
    "additionalProperties": False,
}
ZONE = {
    "type": "object",
    "properties": {"zone": {"enum": ["CET", "UTC"]}},
    "required": ["zone"],
    "additionalProperties": False,
}
TOOLS = [
    {"type": "function", "function": {"name": "get_weather", "parameters": CITY}},
    {"type": "function", "function": {"name": "get_time", "parameters": ZONE}},
]


def _client(grammars: Grammars | None) -> TestClient:
    app = create_app(
        FakeRunner(INFO, NO_LATENCY),
        _ByteTokenizer(),
        ServeConfig(served_model=SERVED),
        grammars=grammars,
    )
    return TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture
def http() -> Iterator[TestClient]:
    with _client(GRAMMARS) as client:
        yield client


def body(seed: int, **fields: Any) -> dict[str, Any]:
    return {
        "model": SERVED,
        "messages": [{"role": "user", "content": "go"}],
        "seed": seed,
        "max_tokens": 300,
        **fields,
    }


def _schema_format(schema: dict[str, Any]) -> dict[str, Any]:
    return {"type": "json_schema", "json_schema": {"name": "flag", "schema": schema}}


def _choice(http: TestClient, **fields: Any) -> dict[str, Any]:
    response = http.post("/v1/chat/completions", json=body(**fields))
    assert response.status_code == 200, response.text
    choice: dict[str, Any] = response.json()["choices"][0]
    return choice


@pytest.mark.parametrize("seed", range(5))
def test_a_json_schema_reply_is_json_the_schema_accepts(http: TestClient, seed: int) -> None:
    choice = _choice(http, seed=seed, response_format=_schema_format(FLAG))
    assert choice["finish_reason"] == "stop"
    jsonschema.validate(json.loads(choice["message"]["content"]), FLAG)


def test_a_streamed_json_schema_reply_is_the_same_json(http: TestClient) -> None:
    whole = _choice(http, seed=3, response_format=_schema_format(FLAG))["message"]["content"]
    with http.stream(
        "POST",
        "/v1/chat/completions",
        json=body(3, stream=True, response_format=_schema_format(FLAG)),
    ) as response:
        events = [line[6:] for line in response.iter_lines() if line.startswith("data: ")]
    chunks = [json.loads(e) for e in events[:-1]]
    assert "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks) == whole


def test_a_json_object_reply_is_one_object_unless_cut_by_max_tokens(http: TestClient) -> None:
    """The fake picks tokens at random, so a string can run on until ``max_tokens``."""
    ends = []
    for seed in range(10):
        choice = _choice(http, seed=seed, response_format={"type": "json_object"})
        content = choice["message"]["content"]
        ends.append(choice["finish_reason"])
        if choice["finish_reason"] == "stop":
            assert isinstance(json.loads(content), dict)
        else:
            assert content.startswith("{")
    assert set(ends) == {"stop", "length"}


@pytest.mark.parametrize("seed", range(5))
def test_required_gives_calls_of_offered_tools(http: TestClient, seed: int) -> None:
    choice = _choice(http, seed=seed, tools=TOOLS, tool_choice="required")
    assert choice["finish_reason"] == "tool_calls"
    calls = choice["message"]["tool_calls"]
    assert calls
    for call in calls:
        schema = {"get_weather": CITY, "get_time": ZONE}[call["function"]["name"]]
        jsonschema.validate(json.loads(call["function"]["arguments"]), schema)


@pytest.mark.parametrize("seed", range(5))
def test_a_named_tool_gives_one_call_of_it(http: TestClient, seed: int) -> None:
    named = {"type": "function", "function": {"name": "get_time"}}
    choice = _choice(http, seed=seed, tools=TOOLS, tool_choice=named)
    assert choice["finish_reason"] == "tool_calls"
    (call,) = choice["message"]["tool_calls"]
    assert call["function"]["name"] == "get_time"
    jsonschema.validate(json.loads(call["function"]["arguments"]), ZONE)


def _error(http: TestClient, **fields: Any) -> tuple[int, str, str | None]:
    response = http.post("/v1/chat/completions", json=body(0, **fields))
    error = ErrorResponse.model_validate(response.json()).error
    return response.status_code, error.code, error.param


def test_a_schema_llguidance_cannot_compile_is_refused(http: TestClient) -> None:
    bad = {"type": "object", "dependentSchemas": {"a": {}}}
    assert _error(http, response_format=_schema_format(bad)) == (
        400,
        "invalid_value",
        "response_format",
    )


@pytest.mark.parametrize(
    ("fields", "param"),
    [
        ({"response_format": {"type": "json_object"}}, "response_format"),
        ({"tools": TOOLS, "tool_choice": "required"}, "tool_choice"),
    ],
    ids=["json", "required"],
)
def test_a_server_without_grammars_refuses_structured_output(
    fields: dict[str, Any], param: str
) -> None:
    with _client(None) as http:
        assert _error(http, **fields) == (400, "unsupported_value", param)


def _structured(http: TestClient) -> dict[tuple[str, str], float]:
    from prometheus_client.parser import text_string_to_metric_families

    text = http.get("/metrics").text
    return {
        (s.labels["kind"], s.labels["outcome"]): s.value
        for family in text_string_to_metric_families(text)
        for s in family.samples
        if s.name == "ullm_structured_output_total"
    }


def test_structured_output_is_counted_by_kind_and_outcome(http: TestClient) -> None:
    assert sum(_structured(http).values()) == 0
    _choice(http, seed=0, response_format=_schema_format(FLAG))
    _choice(http, seed=0, tools=TOOLS, tool_choice="required")
    _error(http, response_format=_schema_format({"type": "nothing"}))
    _choice(http, seed=0)
    counts = _structured(http)
    assert counts[("json_schema", "ok")] == 1
    assert counts[("tool_required", "ok")] == 1
    assert counts[("json_schema", "refused")] == 1
    assert sum(counts.values()) == 3
    assert metric_totals(http.get("/metrics").text)["ullm_tool_calls_total"] >= 1


class _FailingGrammars(Grammars):
    """Compiles a grammar that fails on its fourth call: mid-reply (question 4)."""

    def compile(self, spec: GrammarSpec) -> Constraint:
        return FailsOnCall(INFO.vocab_size, tuple(range(1, 20)), 0, n=4)


def test_a_grammar_that_fails_mid_reply_ends_it_with_an_error_and_is_counted() -> None:
    app = create_app(
        FakeRunner(INFO, NO_LATENCY),
        _ByteTokenizer(),
        ServeConfig(served_model=SERVED),
        grammars=_FailingGrammars(LLTokenizer(TokenizerWrapper(_Vocabulary()))),
    )
    with TestClient(app, base_url="http://127.0.0.1") as http:
        response = http.post(
            "/v1/chat/completions", json=body(0, response_format={"type": "json_object"})
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "engine_unavailable"
        assert _structured(http)[("json_object", "failed")] == 1


ADDRESS = {
    "type": "object",
    "properties": {"home": {"$ref": "#/$defs/City"}, "work": {"$ref": "#/$defs/City"}},
    "required": ["home", "work"],
    "additionalProperties": False,
    "$defs": {"City": {"enum": ["Paris", "Oslo"]}},
}
TREE = {
    "type": "object",
    "properties": {"leaf": {"enum": ["x", "y"]}, "child": {"$ref": "#"}},
    "required": ["leaf"],
    "additionalProperties": False,
}


@pytest.mark.parametrize(
    ("parameters", "seeds"), [(ADDRESS, range(3)), (TREE, range(3))], ids=["defs", "recursive"]
)
def test_a_tools_refs_resolve_against_its_own_parameters(
    http: TestClient, parameters: dict[str, Any], seeds: range
) -> None:
    """The SDK's pydantic_function_tool writes $defs, and a ref is relative to its root."""
    tool = {"type": "function", "function": {"name": "where", "parameters": parameters}}
    for seed in seeds:
        named = {"type": "function", "function": {"name": "where"}}
        choice = _choice(http, seed=seed, tools=[tool], tool_choice=named, max_tokens=2000)
        (call,) = choice["message"]["tool_calls"]
        jsonschema.validate(json.loads(call["function"]["arguments"]), parameters)


@pytest.mark.parametrize(
    "guidance",
    [{"lenient": True}, {"coerce_one_of": True}, {"whitespace_flexible": True}],
    ids=repr,
)
def test_a_clients_x_guidance_changes_nothing(http: TestClient, guidance: dict[str, Any]) -> None:
    unimplemented = {"type": "object", "dependentSchemas": {"a": {}}, "x-guidance": guidance}
    assert _error(http, response_format=_schema_format(unimplemented))[:2] == (
        400,
        "invalid_value",
    )
    overlapping = {"oneOf": [{"type": "integer"}, {"type": "number"}], "x-guidance": guidance}
    assert _error(http, response_format=_schema_format(overlapping))[:2] == (400, "invalid_value")
    tool = {
        "type": "function",
        "function": {"name": "f", "parameters": unimplemented | {"properties": {}}},
    }
    assert _error(http, tools=[tool], tool_choice="required")[:2] == (400, "invalid_value")


def test_a_streamed_reply_is_counted_too() -> None:
    with (
        _client(GRAMMARS) as http,
        http.stream(
            "POST",
            "/v1/chat/completions",
            json=body(0, stream=True, response_format=_schema_format(FLAG)),
        ) as response,
    ):
        assert [line for line in response.iter_lines() if line == "data: [DONE]"]
        assert _structured(http)[("json_schema", "ok")] == 1
    app = create_app(
        FakeRunner(INFO, NO_LATENCY),
        _ByteTokenizer(),
        ServeConfig(served_model=SERVED),
        grammars=_FailingGrammars(LLTokenizer(TokenizerWrapper(_Vocabulary()))),
    )
    with (
        TestClient(app, base_url="http://127.0.0.1") as http,
        http.stream(
            "POST",
            "/v1/chat/completions",
            json=body(0, stream=True, response_format={"type": "json_object"}),
        ) as response,
    ):
        assert any("engine_unavailable" in line for line in response.iter_lines())
        assert _structured(http)[("json_object", "failed")] == 1
