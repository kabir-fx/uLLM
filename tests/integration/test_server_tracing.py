"""O4 on the server: ``api.request`` and the engine's phases as spans (decision 0052)."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode, Tracer
from tests.recording import RecordingRunner
from tests.serving import SERVED, serving_app

from ullm.core.client import EngineClient
from ullm.runner.base import RunnerInfo
from ullm.runner.fake_runner import FakeRunner, FakeTokenizer, Latency
from ullm.server.app import ServeConfig, create_app
from ullm.telemetry import events as ev

INFO = RunnerInfo(model_id="fake", vocab_size=300, eos_token_ids=frozenset({0}), max_model_len=4096)
FAST = Latency(
    prefill_base_ms=2.0, prefill_per_token_ms=0.0, decode_base_ms=1.0, decode_per_row_ms=0.0
)
SLOW_DECODE = Latency(
    prefill_base_ms=0.2, prefill_per_token_ms=0.0, decode_base_ms=20.0, decode_per_row_ms=0.0
)
BODY = {"model": SERVED, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 8}
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT_ID = "00f067aa0ba902b7"
TRACEPARENT = f"00-{TRACE_ID}-{PARENT_ID}-01"
PHASES = ("queue.wait", "engine.prefill", "engine.decode")


@pytest.fixture
def exporter() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    yield exporter
    exporter.shutdown()


def _tracer(exporter: InMemorySpanExporter) -> Tracer:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("test")


def _run(main: Callable[[], Awaitable[None]]) -> None:
    async def bounded() -> None:
        await asyncio.wait_for(main(), timeout=20)

    asyncio.run(bounded())


class _FailsSecondStep(RecordingRunner):
    def execute(self, plan: Any) -> Any:
        if len(self.steps) == 1:
            raise RuntimeError("a runner failure")
        return super().execute(plan)


def _serve(tracer: Tracer | None, latency: Latency = FAST, runner: type = RecordingRunner) -> Any:
    events: list[ev.Event] = []
    app = create_app(
        runner(FakeRunner(INFO, latency)),
        FakeTokenizer(),
        ServeConfig(served_model=SERVED),
        events.append,
        tracer=tracer,
    )
    return serving_app(app)


async def _spans(exporter: InMemorySpanExporter, count: int) -> dict[str, ReadableSpan]:
    """``api.request`` ends after the reply's last byte, so the client may read first."""
    while len(exporter.get_finished_spans()) < count:
        await asyncio.sleep(0.01)
    return {s.name: s for s in exporter.get_finished_spans()}


def _span_id(span: ReadableSpan) -> int:
    assert span.context is not None
    span_id: int = span.context.span_id
    return span_id


def _parent_id(span: ReadableSpan) -> int:
    assert span.parent is not None
    span_id: int = span.parent.span_id
    return span_id


def _times(span: ReadableSpan) -> tuple[int, int]:
    assert span.start_time is not None
    assert span.end_time is not None
    return span.start_time, span.end_time


@pytest.mark.parametrize("streamed", [False, True])
def test_a_reply_is_one_api_request_span_with_the_three_phases_under_it(
    exporter: InMemorySpanExporter, streamed: bool
) -> None:
    async def main() -> None:
        async with _serve(_tracer(exporter)) as client:
            body = {**BODY, "stream": streamed, "stream_options": {"include_usage": True}}
            if not streamed:
                del body["stream_options"]
            response = await client.post(
                "/v1/chat/completions", json=body, headers={"traceparent": TRACEPARENT}
            )
            assert response.status_code == 200
            if streamed:
                chunks = [
                    json.loads(line.removeprefix("data: "))
                    for line in response.text.splitlines()
                    if line.startswith("data: {")
                ]
                usage = chunks[-1]["usage"]
            else:
                usage = response.json()["usage"]
            spans = await _spans(exporter, 4)

        assert sorted(spans) == sorted(["api.request", *PHASES])
        api = spans["api.request"]
        assert api.kind is SpanKind.SERVER
        assert api.parent is not None
        assert api.parent.span_id == int(PARENT_ID, 16)
        assert api.parent.is_remote
        assert api.status.status_code is StatusCode.UNSET
        assert api.attributes is not None
        assert api.attributes["prompt_tokens"] == usage["prompt_tokens"]
        assert api.attributes["completion_tokens"] == usage["completion_tokens"]
        assert api.attributes["cached_tokens"] == 0
        assert api.attributes["finish_reason"] == "length"
        assert str(api.attributes["rid"]).startswith("r1-")
        for span in spans.values():
            assert span.context is not None
            assert span.context.trace_id == int(TRACE_ID, 16)
        for name in PHASES:
            assert _parent_id(spans[name]) == _span_id(api)
        start, end = _times(api)
        times = [start]
        for name in PHASES:
            times += _times(spans[name])
        times.append(end)
        assert times == sorted(times)
        assert spans["queue.wait"].end_time == spans["engine.prefill"].start_time
        assert spans["engine.prefill"].end_time == spans["engine.decode"].start_time
        decode = spans["engine.decode"].attributes
        assert decode is not None
        assert decode["tokens"] == usage["completion_tokens"]
        assert decode["preemptions"] == 0

    _run(main)


def test_the_ticket_carries_the_api_request_span(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    traces = _spy_on_tickets(monkeypatch)

    async def main() -> None:
        async with _serve(_tracer(exporter)) as client:
            await client.post(
                "/v1/chat/completions", json=BODY, headers={"traceparent": TRACEPARENT}
            )
            spans = await _spans(exporter, 4)
        assert traces == [f"00-{TRACE_ID}-{_span_id(spans['api.request']):016x}-01"]

    _run(main)


def test_without_a_tracer_the_ticket_carries_the_clients_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    traces = _spy_on_tickets(monkeypatch)

    async def main() -> None:
        async with _serve(None) as client:
            await client.post(
                "/v1/chat/completions", json=BODY, headers={"traceparent": TRACEPARENT}
            )
            await client.post("/v1/chat/completions", json=BODY)
        assert traces == [TRACEPARENT, None]

    _run(main)


@pytest.mark.parametrize(
    "header",
    [None, "", "garbage", f"00-{'0' * 32}-{PARENT_ID}-01", f"ff-{TRACE_ID}-{PARENT_ID}-01"],
)
def test_a_missing_or_invalid_traceparent_starts_a_new_trace(
    exporter: InMemorySpanExporter, header: str | None
) -> None:
    async def main() -> None:
        async with _serve(_tracer(exporter)) as client:
            headers = {} if header is None else {"traceparent": header}
            await client.post("/v1/chat/completions", json=BODY, headers=headers)
            spans = await _spans(exporter, 4)
        api = spans["api.request"]
        assert api.parent is None
        assert api.context is not None
        assert api.context.trace_id not in {0, int(TRACE_ID, 16)}

    _run(main)


def test_a_client_that_leaves_ends_api_request_with_an_error_and_no_phases(
    exporter: InMemorySpanExporter,
) -> None:
    async def main() -> None:
        async with _serve(_tracer(exporter), SLOW_DECODE) as client:
            body = {**BODY, "stream": True, "max_tokens": 1000}
            async with client.stream("POST", "/v1/chat/completions", json=body) as response:
                lines = response.aiter_lines()
                while not (await anext(lines)).startswith("data: "):
                    pass
            spans = await _spans(exporter, 1)
            await asyncio.sleep(0.1)
        assert list(spans) == ["api.request"]
        assert len(exporter.get_finished_spans()) == 1
        assert spans["api.request"].status.status_code is StatusCode.ERROR

    _run(main)


def test_a_refused_request_ends_api_request_with_an_error(exporter: InMemorySpanExporter) -> None:
    async def main() -> None:
        async with _serve(_tracer(exporter)) as client:
            response = await client.post("/v1/chat/completions", json={**BODY, "model": "other"})
            assert response.status_code == 404
            spans = await _spans(exporter, 1)
        assert list(spans) == ["api.request"]
        assert spans["api.request"].status.status_code is StatusCode.ERROR

    _run(main)


def _spy_on_tickets(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    traces: list[str | None] = []
    submit = EngineClient.submit

    def spy(self: EngineClient, *args: Any, **kwargs: Any) -> Any:
        traces.append(kwargs.get("trace"))
        return submit(self, *args, **kwargs)

    monkeypatch.setattr(EngineClient, "submit", spy)
    return traces


def test_the_phases_match_the_engines_events(exporter: InMemorySpanExporter) -> None:
    """Spans and C2 events read the same four times, so their durations agree within 10 us."""
    events: list[ev.Event] = []
    app = create_app(
        RecordingRunner(FakeRunner(INFO, FAST)),
        FakeTokenizer(),
        ServeConfig(served_model=SERVED),
        events.append,
        tracer=_tracer(exporter),
    )

    async def main() -> None:
        async with serving_app(app) as client:
            await client.post("/v1/chat/completions", json=BODY)
            spans = await _spans(exporter, 4)
        finished = next(e for e in events if isinstance(e, ev.ReqFinished))
        for name, ms in (
            ("queue.wait", finished.timings.queue_ms),
            ("engine.decode", finished.timings.e2e_ms - finished.timings.ttft_ms),
        ):
            span = spans[name]
            assert span.end_time is not None
            assert span.start_time is not None
            assert abs((span.end_time - span.start_time) / 1e6 - ms) < 0.01

    _run(main)


@pytest.mark.parametrize("streamed", [False, True])
def test_an_engine_failure_ends_api_request_with_its_reason_and_no_phases(
    exporter: InMemorySpanExporter, streamed: bool
) -> None:
    async def main() -> None:
        async with _serve(_tracer(exporter), runner=_FailsSecondStep) as client:
            await client.post("/v1/chat/completions", json={**BODY, "stream": streamed})
            spans = await _spans(exporter, 1)
            await asyncio.sleep(0.1)
        assert list(spans) == ["api.request"]
        assert len(exporter.get_finished_spans()) == 1
        status = spans["api.request"].status
        assert status.status_code is StatusCode.ERROR
        assert status.description == "error"

    _run(main)
