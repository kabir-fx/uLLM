"""The load generators (B1): a closed loop of N clients that take requests from one queue in
workload order (decision 0013), and an open loop that sends at Poisson arrival times
(decision 0025). Both stream each reply over raw SSE and time every content chunk."""

import asyncio
import json
import math
import random
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import httpx2
from bench.schema import COMMON_FIELDS, AnyRequest, Sent, TraceRequest, Usage

TEMPERATURE = 0.0


@dataclass
class Reply:
    """What one SSE stream said, built one ``data:`` payload at a time."""

    chunk_ms: list[float] = field(default_factory=list)
    usage: Usage | None = None
    finish_reason: str | None = None
    error: str | None = None
    done: bool = False

    def take(self, data: str, at_ms: float) -> None:
        if data == "[DONE]":
            self.done = True
            return
        try:
            event = json.loads(data)
            if "error" in event:
                self.error = json.dumps(event["error"])
                return
            if usage := event.get("usage"):
                details = usage.get("prompt_tokens_details") or {}
                self.usage = Usage(
                    prompt_tokens=usage["prompt_tokens"],
                    completion_tokens=usage["completion_tokens"],
                    cached_tokens=details.get("cached_tokens"),
                )
            for choice in event.get("choices", []):
                if choice.get("delta", {}).get("content"):
                    self.chunk_ms.append(at_ms)
                if choice.get("finish_reason"):
                    self.finish_reason = choice["finish_reason"]
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            self.error = f"unreadable payload {data[:200]!r}: {type(e).__name__}: {e}"

    def outcome_error(self) -> str | None:
        if self.error is not None:
            return self.error
        if not self.done:
            return "the stream ended without [DONE]"
        if self.usage is None:
            return "no usage chunk"
        return None


async def send(
    client: httpx2.AsyncClient,
    model: str,
    request: AnyRequest,
    template_kwargs: dict[str, bool],
    *,
    extra_body: Mapping[str, object],
) -> tuple[Reply, float]:
    """Stream one request. Returns the reply and its end time, both in ms after the send.
    ``extra_body`` adds fields for one target and may not replace one that every target gets
    (rule 7)."""
    if clash := sorted(extra_body.keys() & set(COMMON_FIELDS)):
        raise ValueError(f"extra body fields replace fields every target gets: {clash}")
    body = {
        "model": model,
        **request.prompt_fields(),
        "max_tokens": request.max_tokens,
        "temperature": TEMPERATURE,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": template_kwargs,
        **extra_body,
    }
    reply = Reply()
    start = time.perf_counter()
    try:
        async with client.stream("POST", "/v1/chat/completions", json=body) as response:
            if response.status_code != 200:
                text = (await response.aread()).decode(errors="replace")
                reply.error = f"HTTP {response.status_code}: {text}"
            else:
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        reply.take(line[len("data: ") :], (time.perf_counter() - start) * 1000)
    except httpx2.HTTPError as e:
        reply.error = f"{type(e).__name__}: {e}"
    return reply, (time.perf_counter() - start) * 1000


async def closed_loop(
    client: httpx2.AsyncClient,
    model: str,
    requests: Sequence[AnyRequest],
    concurrency: int,
    template_kwargs: dict[str, bool],
    *,
    extra_body: Mapping[str, object],
) -> list[Sent]:
    """Send every request with at most ``concurrency`` open, in order. Returns them in
    workload order."""
    queue = list(enumerate(requests))
    queue.reverse()
    sent: list[Sent | None] = [None] * len(requests)

    async def client_loop() -> None:
        while queue:
            i, request = queue.pop()
            sent[i] = await _timed(client, model, request, template_kwargs, extra_body)

    await asyncio.gather(*(client_loop() for _ in range(concurrency)))
    return [s for s in sent if s is not None]


def arrival_offsets(n: int, rate_per_s: float, seed: int) -> list[float]:
    """Seconds after the start at which each of ``n`` requests arrives: a Poisson process at
    ``rate_per_s``, the same for the same seed."""
    if not (rate_per_s > 0 and math.isfinite(rate_per_s)):
        raise ValueError(f"the rate must be positive and finite, not {rate_per_s}")
    rng = random.Random(seed)
    offsets: list[float] = []
    at = 0.0
    for _ in range(n):
        at += rng.expovariate(rate_per_s)
        offsets.append(at)
    return offsets


async def open_loop(
    client: httpx2.AsyncClient,
    model: str,
    requests: Sequence[AnyRequest],
    rate_per_s: float,
    seed: int,
    template_kwargs: dict[str, bool],
    *,
    extra_body: Mapping[str, object],
) -> list[Sent]:
    """Send each request at its arrival time, however many are open. Returns them in
    workload order."""
    offsets = arrival_offsets(len(requests), rate_per_s, seed)
    loop = asyncio.get_running_loop()
    start = loop.time()

    async def arrive(request: AnyRequest, offset: float) -> Sent:
        await asyncio.sleep(start + offset - loop.time())
        return await _timed(client, model, request, template_kwargs, extra_body)

    return list(await asyncio.gather(*map(arrive, requests, offsets)))


async def recorded_loop(
    client: httpx2.AsyncClient,
    model: str,
    requests: Sequence[TraceRequest],
    template_kwargs: dict[str, bool],
    *,
    extra_body: Mapping[str, object],
) -> list[Sent]:
    """Send each request at its recorded offset, however many are open (decision 0050).
    Returns them in the order given."""
    loop = asyncio.get_running_loop()
    start = loop.time()

    async def arrive(request: TraceRequest) -> Sent:
        await asyncio.sleep(start + request.offset_s - loop.time())
        return await _timed(client, model, request, template_kwargs, extra_body)

    return list(await asyncio.gather(*map(arrive, requests)))


async def _timed(
    client: httpx2.AsyncClient,
    model: str,
    request: AnyRequest,
    template_kwargs: dict[str, bool],
    extra_body: Mapping[str, object],
) -> Sent:
    sent_unix = time.time()
    reply, end_ms = await send(client, model, request, template_kwargs, extra_body=extra_body)
    return Sent(
        id=request.id,
        sent_unix=sent_unix,
        chunk_ms=tuple(reply.chunk_ms),
        end_ms=end_ms,
        usage=reply.usage,
        finish_reason=reply.finish_reason,
        error=reply.outcome_error(),
    )
