"""O4: ``api.request`` and the engine's phases as OpenTelemetry spans (decision 0051).

The engine thread makes no span. It returns the phase times on ``Finished``, and the API
thread records them here, after the fact, with their real start and end times.
"""

import time
from collections.abc import Callable, Mapping

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased
from opentelemetry.trace import SpanKind, Status, StatusCode, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from ullm.core.engine import Finished
from ullm.telemetry.bus import TelemetryClock

# Built here, not taken from the global default, so no environment variable changes it.
_PROPAGATOR = TraceContextTextMapPropagator()


def provider(endpoint: str, instance: str, *, timeout_s: float) -> TracerProvider:
    """Spans go to ``<endpoint>/v1/traces`` as OTLP/HTTP from the SDK's own thread. The
    caller shuts it down, which sends what is left; an export, retries included, gives up
    after ``timeout_s``, so a collector that is down cannot hold the shutdown longer."""
    tracers = TracerProvider(
        sampler=ParentBased(ALWAYS_ON),
        resource=Resource({"service.name": "ullm", "service.instance.id": instance}),
    )
    exporter = OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces", timeout=timeout_s)
    tracers.add_span_processor(BatchSpanProcessor(exporter))
    return tracers


def unix_ns(clock: TelemetryClock) -> Callable[[float], int]:
    """A telemetry time in Unix nanoseconds. ``epoch_unix_ms`` is whole milliseconds, so the
    offset is read here from both clocks at once."""
    at_epoch = time.time_ns() - round((clock.monotonic() - clock.epoch) * 1e9)
    return lambda ms: at_epoch + round(ms * 1e6)


class RequestSpan:
    """One ``api.request``: a child of the caller's ``traceparent`` when it is valid, else a
    new trace. ``end`` ends it once; later calls do nothing."""

    def __init__(
        self, tracer: Tracer, headers: Mapping[str, str], unix_ns: Callable[[float], int]
    ) -> None:
        self._tracer = tracer
        self._unix_ns = unix_ns
        self._span = tracer.start_span(
            "api.request", _PROPAGATOR.extract(headers), kind=SpanKind.SERVER
        )
        self._ended = False

    @property
    def traceparent(self) -> str | None:
        """For the ticket. With a no-op tracer, the caller's own context: a valid header comes
        back in canonical form, an invalid one as ``None``."""
        carrier: dict[str, str] = {}
        _PROPAGATOR.inject(carrier, trace.set_span_in_context(self._span))
        return carrier.get("traceparent")

    def submitted(self, rid: str) -> None:
        self._span.set_attribute("rid", rid)

    def finished(self, done: Finished, finish_reason: str) -> None:
        """``finish_reason`` is the reply's, which is ``tool_calls`` where the engine saw
        ``stop`` (decision 0044)."""
        p = done.phases
        self._span.set_attributes(
            {
                "prompt_tokens": done.prompt_tokens,
                "completion_tokens": done.completion_tokens,
                "cached_tokens": done.cached_tokens,
                "finish_reason": finish_reason,
            }
        )
        parent = trace.set_span_in_context(self._span)
        for name, start, end, attributes in (
            ("queue.wait", p.arrived_ms, p.admitted_ms, {}),
            ("engine.prefill", p.admitted_ms, p.first_token_ms, {}),
            (
                "engine.decode",
                p.first_token_ms,
                p.finished_ms,
                {"tokens": done.completion_tokens, "preemptions": p.preemptions},
            ),
        ):
            span = self._tracer.start_span(
                name, parent, attributes=attributes, start_time=self._unix_ns(start)
            )
            span.end(end_time=self._unix_ns(end))

    def end(self, error: str | None = None) -> None:
        if self._ended:
            return
        self._ended = True
        if error is not None:
            self._span.set_status(Status(StatusCode.ERROR, error))
        self._span.end()
