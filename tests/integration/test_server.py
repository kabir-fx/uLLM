"""A1 over HTTP, in process: C1's replies and errors, and C4's health (decision 0011)."""

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient
from tests.recording import RecordingRunner, tokens_by_rid

from ullm.core.client import EngineClient, RequestStream
from ullm.core.engine import EngineConfig
from ullm.runner.base import RunnerInfo, SamplingParams
from ullm.runner.fake_runner import FakeRunner, FakeTokenizer, Latency
from ullm.server.app import MAX_LOGGED_FIELDS, ServeConfig, create_app
from ullm.server.schemas import ChatCompletion, ChatCompletionChunk, ErrorResponse
from ullm.telemetry import events as ev

SERVED = "fake-model"
INFO = RunnerInfo(model_id="fake", vocab_size=300, eos_token_ids=frozenset({0}), max_model_len=64)
FAST = Latency(
    prefill_base_ms=0.2, prefill_per_token_ms=0.0, decode_base_ms=0.2, decode_per_row_ms=0.0
)
SLOW = Latency(
    prefill_base_ms=0.2, prefill_per_token_ms=0.0, decode_base_ms=50.0, decode_per_row_ms=0.0
)
PROMPT_TOKENS = len("user\nhi\n")  # FakeTokenizer: one token per byte
TERMINAL = "http://localhost:5173"
LOCAL = "http://127.0.0.1:8000"


def body(**fields: Any) -> dict[str, Any]:
    return {
        "model": SERVED,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 5,
        **fields,
    }


class Server:
    def __init__(
        self,
        runner: RecordingRunner | None = None,
        engine: EngineConfig | None = None,
        default_max_tokens: int = 4,
        reply_keepalive_s: float = 10.0,
    ) -> None:
        self.runner = runner or RecordingRunner(FakeRunner(INFO, FAST))
        self.events: list[ev.Event] = []
        config = ServeConfig(
            served_model=SERVED,
            default_max_tokens=default_max_tokens,
            engine=engine or EngineConfig(),
            reply_keepalive_s=reply_keepalive_s,
        )
        self.app: FastAPI = create_app(self.runner, FakeTokenizer(), config, self.events.append)

    def sampled_text(self, completion_id: str) -> str:
        rid = completion_id.removeprefix("chatcmpl-")
        return "".join(f" t{t}" for t in tokens_by_rid(self.events, self.runner.steps)[rid])


@pytest.fixture
def server() -> Server:
    return Server()


@pytest.fixture
def http(server: Server) -> Iterator[TestClient]:
    with TestClient(server.app, base_url=LOCAL) as client:
        yield client


def sse_events(lines: Iterator[str]) -> list[str]:
    """The ``data:`` payloads, in order."""
    return [line.removeprefix("data: ") for line in lines if line.startswith("data: ")]


def error_of(response: Any) -> tuple[int, str, str | None]:
    err = ErrorResponse.model_validate(response.json()).error
    return response.status_code, err.code, err.param


def test_models_lists_the_served_id(http: TestClient) -> None:
    reply = http.get("/v1/models").json()
    assert [m["id"] for m in reply["data"]] == [SERVED]


def test_a_reply_is_the_engines_tokens_with_exact_usage(server: Server, http: TestClient) -> None:
    response = http.post("/v1/chat/completions", json=body())
    assert response.status_code == 200
    reply = ChatCompletion.model_validate(response.json())
    assert reply.model == SERVED
    assert reply.choices[0].finish_reason == "length"
    assert reply.choices[0].message.content == server.sampled_text(reply.id)
    usage = reply.usage
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (
        PROMPT_TOKENS,
        5,
        PROMPT_TOKENS + 5,
    )


def test_the_default_output_limit_applies_without_max_tokens(http: TestClient) -> None:
    reply = http.post("/v1/chat/completions", json={**body(), "max_tokens": None}).json()
    assert reply["usage"]["completion_tokens"] == 4


@pytest.mark.parametrize("include_usage", [True, False])
def test_a_stream_follows_c1s_order(server: Server, http: TestClient, include_usage: bool) -> None:
    request = body(stream=True, stream_options={"include_usage": include_usage})
    with http.stream("POST", "/v1/chat/completions", json=request) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        payloads = sse_events(response.iter_lines())
    assert payloads[-1] == "[DONE]"
    chunks = [ChatCompletionChunk.model_validate_json(p) for p in payloads[:-1]]
    assert len({c.id for c in chunks}) == 1
    assert chunks[0].choices[0].delta.role == "assistant"
    if include_usage:
        *chunks, usage = chunks
        assert usage.choices == []
        assert usage.usage is not None
        assert (usage.usage.prompt_tokens, usage.usage.completion_tokens) == (PROMPT_TOKENS, 5)
    assert all(c.usage is None for c in chunks)
    assert [c.choices[0].finish_reason for c in chunks] == [None] * (len(chunks) - 1) + ["length"]
    text = "".join(c.choices[0].delta.content or "" for c in chunks)
    assert text == server.sampled_text(chunks[0].id)


LONG = "x" * 40  # 46 prompt tokens: two full 16-token blocks, then 14 tokens


def _cached(http: TestClient, stream: bool) -> int:
    request = body(messages=[{"role": "user", "content": LONG}], stream=stream)
    if not stream:
        return ChatCompletion.model_validate(
            http.post("/v1/chat/completions", json=request).json()
        ).usage.prompt_tokens_details.cached_tokens
    request["stream_options"] = {"include_usage": True}
    with http.stream("POST", "/v1/chat/completions", json=request) as response:
        *_, last, done = sse_events(response.iter_lines())
    assert done == "[DONE]"
    usage = ChatCompletionChunk.model_validate_json(last).usage
    assert usage is not None
    return usage.prompt_tokens_details.cached_tokens


@pytest.mark.parametrize("stream", [False, True])
def test_a_repeated_prompt_reports_its_cached_tokens(http: TestClient, stream: bool) -> None:
    assert [_cached(http, stream) for _ in range(2)] == [0, 32]


def _salted(http: TestClient, salt: str | None) -> int:
    request = body(messages=[{"role": "user", "content": LONG}], cache_salt=salt)
    reply = http.post("/v1/chat/completions", json=request)
    assert reply.status_code == 200, reply.text
    return ChatCompletion.model_validate(reply.json()).usage.prompt_tokens_details.cached_tokens


def test_a_repeated_prompt_hits_only_under_its_own_cache_salt(http: TestClient) -> None:
    """Decision 0039: absent and null are one shared namespace."""
    salts = ["a", "b", None, "a", "b", None]
    assert [_salted(http, s) for s in salts] == [0, 0, 0, 32, 32, 32]


def test_the_cache_salt_is_never_logged(http: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    request = body(cache_salt="s3cret-salt", metadata={"k": "v"})
    assert http.post("/v1/chat/completions", json=request).status_code == 200
    assert "metadata" in caplog.text  # the unknown-field warning ran
    assert "cache_salt" not in caplog.text
    assert "s3cret-salt" not in caplog.text


def test_with_the_cache_off_no_reply_reports_cached_tokens() -> None:
    server = Server(engine=EngineConfig(prefix_cache=False))
    with TestClient(server.app, base_url=LOCAL) as http:
        assert [_cached(http, stream) for stream in (False, True)] == [0, 0]


def test_each_sse_event_is_one_data_line_then_a_blank_line(http: TestClient) -> None:
    request = body(stream=True, stream_options={"include_usage": True})
    with http.stream("POST", "/v1/chat/completions", json=request) as response:
        raw = b"".join(response.iter_bytes()).decode()
    events = raw.split("\n\n")
    assert events.pop() == ""
    assert all(e.startswith("data: ") and not {"\n", "\r"} & set(e) for e in events)
    assert events[-1] == "data: [DONE]"
    for event in events[:-1]:
        ChatCompletionChunk.model_validate_json(event.removeprefix("data: "))


def test_a_stream_gets_keepalive_comments_only_until_the_engines_first_output() -> None:
    # A request waiting in the queue sends nothing, and the router cuts a reply silent for its
    # chunk gap. After the first output, silence means a stuck engine, which the gap must
    # still cut (decision 0045). Here the prefill and each decode step outlast the keepalive.
    slow = Latency(
        prefill_base_ms=50.0, prefill_per_token_ms=0.0, decode_base_ms=50.0, decode_per_row_ms=0.0
    )
    server = Server(RecordingRunner(FakeRunner(INFO, slow)), reply_keepalive_s=0.01)
    with (
        TestClient(server.app, base_url=LOCAL) as http,
        http.stream("POST", "/v1/chat/completions", json=body(stream=True)) as response,
    ):
        lines = [line for line in response.iter_lines() if line]
    assert all(line.startswith("data: ") or line == ": keepalive" for line in lines)
    first_content = next(i for i, line in enumerate(lines) if '"content"' in line)
    assert lines[:first_content].count(": keepalive") >= 2  # the 50 ms prefill holds about 5
    assert ": keepalive" not in lines[first_content:]
    data = sse_events(iter(lines))
    assert data[-1] == "[DONE]"
    assert len(data) == 1 + 5 + 1  # the role chunk, one chunk per token, [DONE]


def test_a_stop_string_ends_the_reply_and_is_never_sent(http: TestClient) -> None:
    # FakeDetokenizer spells every token " t<id>", so the first token holds the stop string.
    reply = http.post("/v1/chat/completions", json=body(stop=" t")).json()
    assert reply["choices"][0]["finish_reason"] == "stop"
    assert reply["choices"][0]["message"]["content"] == ""
    request = body(stop=" t", stream=True)
    with http.stream("POST", "/v1/chat/completions", json=request) as response:
        payloads = sse_events(response.iter_lines())
    last = json.loads(payloads[-2])["choices"][0]
    assert last["finish_reason"] == "stop"
    assert "content" not in last["delta"]


@pytest.mark.parametrize(
    ("request_body", "status", "code", "param"),
    [
        ("{not json", 400, "invalid_value", None),
        ({"model": SERVED}, 400, "invalid_value", "messages"),
        (body(n=2), 400, "unsupported_parameter", "n"),
        (body(chat_template_kwargs={"tools": []}), 400, "unsupported_parameter", None),
        (body(temperature=1e-40), 400, "invalid_value", "temperature"),
        (body(max_tokens=64 - PROMPT_TOKENS + 1), 400, "context_length_exceeded", "messages"),
        (body(model="gpt-4o"), 404, "model_not_found", "model"),
    ],
    ids=["bad-json", "no-messages", "n", "template-kwargs", "temperature", "context", "model"],
)
def test_errors_use_openais_format(
    http: TestClient, request_body: Any, status: int, code: str, param: str | None
) -> None:
    content = request_body if isinstance(request_body, str) else json.dumps(request_body)
    response = http.post(
        "/v1/chat/completions", content=content, headers={"content-type": "application/json"}
    )
    got_status, got_code, got_param = error_of(response)
    assert (got_status, got_code) == (status, code)
    if param is not None:
        assert got_param == param


def test_an_error_never_echoes_the_prompt(http: TestClient) -> None:
    secret = "my-secret-prompt"
    request = body(messages=[{"role": "user", "content": secret}], max_tokens=64)
    response = http.post("/v1/chat/completions", json=request)
    assert error_of(response)[1] == "context_length_exceeded"
    assert secret not in response.text


def test_a_full_engine_replies_503_queue_full_with_retry_after() -> None:
    server = Server(RecordingRunner(FakeRunner(INFO, SLOW)), EngineConfig(max_in_flight=1))
    with (
        TestClient(server.app, base_url=LOCAL) as http,
        http.stream("POST", "/v1/chat/completions", json=body(stream=True)) as first,
    ):
        assert first.status_code == 200
        refused = http.post("/v1/chat/completions", json=body())
        assert error_of(refused)[:2] == (503, "queue_full")
        assert refused.headers["retry-after"] == "1"


class _FailsSecondStep(RecordingRunner):
    def execute(self, plan: Any) -> Any:
        if len(self.steps) == 1:
            raise RuntimeError("a runner failure")
        return super().execute(plan)


def test_a_failure_mid_stream_sends_an_error_event_and_no_done() -> None:
    server = Server(_FailsSecondStep(FakeRunner(INFO, FAST)))
    with (
        TestClient(server.app, base_url=LOCAL) as http,
        http.stream("POST", "/v1/chat/completions", json=body(stream=True)) as response,
    ):
        payloads = sse_events(response.iter_lines())
        assert response.status_code == 200
        assert http.get("/health").json()["alive"]
    assert "[DONE]" not in payloads
    err = ErrorResponse.model_validate_json(payloads[-1]).error
    assert (err.type, err.code) == ("server_error", "engine_unavailable")
    assert json.loads(payloads[1])["choices"][0]["delta"]["content"]  # the prefill's token


def test_a_failure_before_a_plain_reply_is_503() -> None:
    server = Server(_FailsSecondStep(FakeRunner(INFO, FAST)))
    with TestClient(server.app, base_url=LOCAL) as http:
        response = http.post("/v1/chat/completions", json=body())
    assert error_of(response)[:2] == (503, "engine_unavailable")
    assert response.headers["retry-after"] == "1"


class _DiesOnAdd(RecordingRunner):
    def add(self, seq: int, sampling: SamplingParams) -> None:
        raise RuntimeError("a bug in the core")


def test_health_reports_a_dead_engine_and_requests_get_503() -> None:
    server = Server(_DiesOnAdd(FakeRunner(INFO, FAST)))
    with TestClient(server.app, base_url=LOCAL) as http:
        assert http.get("/health").status_code == 200
        assert error_of(http.post("/v1/chat/completions", json=body()))[:2] == (
            503,
            "engine_unavailable",
        )
        health = http.get("/health")
        assert health.status_code == 503
        assert health.json()["alive"] is False
        # A dead engine holds no KV: the client reports the idle pool (0035).
        assert health.json()["kv"]["free"] == health.json()["kv"]["num_blocks"]
        assert health.json()["kv"]["in_use"] == 0
        refused = http.post("/v1/chat/completions", json=body())
        assert error_of(refused)[:2] == (503, "engine_unavailable")
        assert refused.headers["retry-after"] == "1"


def test_health_reports_the_load(http: TestClient) -> None:
    response = http.get("/health")
    assert response.status_code == 200
    # C4: the load summary carries the pool from M3 (decisions 0011, 0035 and 0037).
    pool = {
        "num_blocks": 2560,
        "block_size": 16,
        "free": 2560,
        "in_use": 0,
        "cached": 0,
        "empty_slots": 0,
        "evictions": 0,
    }
    assert response.json() == {
        "alive": True,
        "in_flight": 0,
        "waiting": 0,
        "running": 0,
        "kv": pool,
    }


def test_x_request_id_is_echoed_only_when_sent(http: TestClient) -> None:
    sent = http.post("/v1/chat/completions", json=body(), headers={"x-request-id": "abc-1"})
    assert sent.headers["x-request-id"] == "abc-1"
    assert "x-request-id" not in http.post("/v1/chat/completions", json=body()).headers
    assert http.get("/health", headers={"x-request-id": "h"}).headers["x-request-id"] == "h"


def test_traceparent_rides_on_the_ticket(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []
    real: Callable[..., RequestStream] = EngineClient.submit

    def spy(self: EngineClient, *args: Any, **kwargs: Any) -> RequestStream:
        seen.append(kwargs.get("trace"))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(EngineClient, "submit", spy)
    traceparent = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    with TestClient(server.app, base_url=LOCAL) as http:
        http.post("/v1/chat/completions", json=body(), headers={"traceparent": traceparent})
        http.post("/v1/chat/completions", json=body())
    assert seen == [traceparent, None]


@pytest.mark.parametrize(("origin", "allowed"), [(TERMINAL, True), ("http://evil.test", False)])
def test_cors_allows_only_the_terminal(http: TestClient, origin: str, allowed: bool) -> None:
    preflight = http.options(
        "/v1/chat/completions",
        headers={
            "origin": origin,
            "access-control-request-method": "POST",
            "access-control-request-headers": "content-type",
        },
    )
    assert (preflight.headers.get("access-control-allow-origin") == origin) is allowed


def test_a_cross_origin_simple_post_runs_nothing(server: Server, http: TestClient) -> None:
    # A page on any origin may send text/plain with no preflight; only JSON is a request.
    response = http.post(
        "/v1/chat/completions",
        content=json.dumps(body()),
        headers={"content-type": "text/plain", "origin": "http://evil.test"},
    )
    assert error_of(response)[:2] == (400, "invalid_value")
    assert server.runner.adds == 0


def test_a_foreign_host_is_refused(server: Server, http: TestClient) -> None:
    # A DNS-rebound page reaches 127.0.0.1 under its own host name.
    response = http.post("/v1/chat/completions", json=body(), headers={"host": "evil.test"})
    assert response.status_code == 400
    assert server.runner.adds == 0
    assert http.get("/health", headers={"host": "localhost:8000"}).status_code == 200


def test_a_body_too_large_for_the_context_is_refused_before_parsing(
    server: Server, http: TestClient
) -> None:
    huge = "x" * 2_000_000  # FakeTokenizer: one token per byte, against a 64-token context
    response = http.post(
        "/v1/chat/completions", json=body(messages=[{"role": "user", "content": huge}])
    )
    assert error_of(response)[:2] == (400, "invalid_value")
    assert huge not in response.text
    assert server.runner.adds == 0


def test_unknown_field_logging_is_bounded(
    http: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    extras = {f"x{i}": 1 for i in range(100)}
    with caplog.at_level(logging.WARNING, logger="ullm.server"):
        for _ in range(3):
            assert http.post("/v1/chat/completions", json=body(**extras)).is_success
    logged = [r for r in caplog.records if r.name.startswith("ullm.server")]
    assert len(logged) == MAX_LOGGED_FIELDS


def test_each_unknown_field_is_logged_once(
    http: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="ullm.server"):
        for _ in range(2):
            assert http.post("/v1/chat/completions", json=body(user="u", metadata={})).is_success
    logged = [r.getMessage() for r in caplog.records if r.name.startswith("ullm.server")]
    assert len(logged) == 2
    assert any("metadata" in m for m in logged)
    assert any("user" in m for m in logged)


# --- /admin/limits (decision 0053) ------------------------------------------------


def test_admin_limits_reads_the_engines_limits(http: TestClient) -> None:
    response = http.get("/admin/limits")
    assert response.status_code == 200
    assert response.json() == {"max_num_seqs": 16, "max_in_flight": 64}


def test_admin_limits_sets_either_limit_and_returns_both(server: Server, http: TestClient) -> None:
    response = http.post("/admin/limits", json={"max_num_seqs": 2})
    assert response.json() == {"max_num_seqs": 2, "max_in_flight": 64}
    response = http.post("/admin/limits", json={"max_in_flight": 5})
    assert response.json() == {"max_num_seqs": 2, "max_in_flight": 5}
    assert http.get("/admin/limits").json() == {"max_num_seqs": 2, "max_in_flight": 5}
    http.post("/v1/chat/completions", json=body())  # the engine drains its tickets to run it
    changed = [e for e in server.events if isinstance(e, ev.LimitsChanged)]
    assert [c.limits.max_num_seqs for c in changed] == [2]


@pytest.mark.parametrize(
    ("payload", "param"),
    [
        ({}, None),
        ({"max_num_seqs": 0}, "max_num_seqs"),
        ({"max_num_seqs": ev.MAX_OWNERS + 1}, "max_num_seqs"),
        ({"max_num_seqs": "2"}, "max_num_seqs"),
        ({"max_num_seqs": 2.0}, "max_num_seqs"),
        ({"max_num_seqs": True}, "max_num_seqs"),
        ({"max_in_flight": 0}, "max_in_flight"),
        ({"max_num_seqs": 2, "max_in_flight": -1}, "max_in_flight"),
        ({"policy": "fcfs"}, "policy"),
        ([1], None),
    ],
    ids=repr,
)
def test_admin_limits_refuses_a_bad_body_and_changes_nothing(
    http: TestClient, payload: Any, param: str | None
) -> None:
    response = http.post("/admin/limits", json=payload)
    status, code, got_param = error_of(response)
    assert (status, code) == (400, "invalid_value")
    if param is not None:
        assert got_param == param
    assert http.get("/admin/limits").json() == {"max_num_seqs": 16, "max_in_flight": 64}


def test_admin_limits_refuses_a_body_that_is_not_json(http: TestClient) -> None:
    response = http.post(
        "/admin/limits", content=b'{"max_num_seqs": 1}', headers={"content-type": "text/plain"}
    )
    assert response.status_code == 400
    assert http.get("/admin/limits").json()["max_num_seqs"] == 16


def test_admin_limits_refuses_another_host(http: TestClient) -> None:
    response = http.post("/admin/limits", json={"max_num_seqs": 1}, headers={"host": "evil.test"})
    assert response.status_code == 400
    assert http.get("/admin/limits").json()["max_num_seqs"] == 16


@pytest.mark.parametrize("origin", [TERMINAL, "http://evil.test"])
def test_admin_limits_refuses_any_browser_origin(http: TestClient, origin: str) -> None:
    headers = {"origin": origin}
    response = http.post("/admin/limits", json={"max_in_flight": 1}, headers=headers)
    assert error_of(response)[:2] == (400, "invalid_value")
    assert http.get("/admin/limits", headers=headers).status_code == 400
    assert http.get("/admin/limits").json()["max_in_flight"] == 64
