"""Structured output on JSONSchemaBench through ``ullm serve`` (Q6, decision 0048).

Each schema is asked twice, with ``response_format: json_schema`` and with ``text``, greedy,
thinking off, one request at a time. BFCL runs again with ``tool_choice: "required"``. The
throughput run sends the same schemas from 8 clients to ``--max-num-seqs 8``, constrained and
free, each on a fresh server.

    uv run python -m evals.structured --model qwen3-0.6b-bf16 --out evals/results/m6/t3-bf16
    uv run python -m evals.structured --throughput --out bench/results/m6/t3-throughput

Exits 0 when the run finished, 1 when a request fails, and 2 when the output directory is
refused.
"""

import argparse
import asyncio
import json
import re
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

import httpx2
from bench.analysis import nearest_rank
from bench.conditions import environment
from evals import data, tool_calls
from evals.data import SchemaItem
from evals.exact_match import CHAT_TEMPLATE_KWARGS, MAX_TOKENS
from evals.run import free_port, refusal
from evals.schema import (
    Latency,
    SchemaItemResult,
    SchemaOutcome,
    SchemaValidity,
    StructuredResult,
    StructuredThroughput,
    ThroughputSide,
)
from evals.serve import session
from jsonschema.validators import validator_for

from ullm.models import DEFAULT_MODEL, MODELS

# JSONSchemaBench's own instruction, core/messages.py at 8003e84 (evals/datasets/.../README.md).
SYSTEM_PROMPT = "You need to generate a JSON object that matches the schema below."
CONCURRENCY = 8
_FENCE = re.compile(r"```(?:json)?\n(.*)\n```", re.DOTALL)


def body(served: str, item: SchemaItem, constrained: bool) -> dict[str, Any]:
    response_format = (
        {"type": "json_schema", "json_schema": {"name": "schema", "schema": item.schema}}
        if constrained
        else {"type": "text"}
    )
    return {
        "model": served,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(item.schema)},
        ],
        "response_format": response_format,
        "max_tokens": MAX_TOKENS,
        "temperature": 0.0,
        "chat_template_kwargs": CHAT_TEMPLATE_KWARGS,
    }


def label(
    schema: dict[str, Any], finish_reason: str, content: str
) -> tuple[SchemaOutcome, tuple[str, ...]]:
    """A reply's outcome, and why its schema refused it. The schema names its own draft."""
    if finish_reason == "length":
        return "truncated", ()
    try:
        value = json.loads(content)
    except ValueError:
        return "not_json", ()
    errors = tuple(e.message for e in validator_for(schema)(schema).iter_errors(value))
    return ("invalid" if errors else "valid"), errors


def valid_in_fence(schema: dict[str, Any], content: str) -> bool:
    """Whether the reply is one ```json fence around JSON the schema accepts: not scored as
    valid, since a client parsing the reply as JSON would fail."""
    match = _FENCE.fullmatch(content.strip())
    return match is not None and label(schema, "stop", match.group(1))[0] == "valid"


async def ask(
    client: httpx2.AsyncClient, served: str, item: SchemaItem, constrained: bool
) -> SchemaItemResult:
    response = await client.post("/v1/chat/completions", json=body(served, item, constrained))
    if response.status_code == 400:
        message = response.json()["error"]["message"]
        return SchemaItemResult(
            id=item.id,
            outcome="refused",
            errors=(message,),
            finish_reason=None,
            completion_tokens=0,
            content=None,
        )
    response.raise_for_status()
    reply = response.json()
    choice = reply["choices"][0]
    content = choice["message"]["content"] or ""
    outcome, errors = label(item.schema, choice["finish_reason"], content)
    return SchemaItemResult(
        id=item.id,
        outcome=outcome,
        errors=errors,
        finish_reason=choice["finish_reason"],
        completion_tokens=reply["usage"]["completion_tokens"],
        content=content,
        valid_in_fence=outcome == "not_json" and valid_in_fence(item.schema, content),
    )


async def ask_all(
    client: httpx2.AsyncClient, served: str, items: Sequence[SchemaItem], constrained: bool
) -> list[SchemaItemResult]:
    return [await ask(client, served, item, constrained) for item in items]


def _launch(key: str, port: int, max_num_seqs: int) -> str:
    return (
        f"{sys.executable} -m ullm.cli serve --model {key} --port {port}"
        f" --max-num-seqs {max_num_seqs} --telemetry off"
    )


async def _validity(
    key: str, items: Sequence[SchemaItem], constrained: bool, log: Path
) -> tuple[SchemaValidity, list[SchemaItemResult]]:
    port = free_port()
    results, wall_s, _ = await session(
        _launch(key, port, 1),
        port,
        log,
        lambda client, served: ask_all(client, served, items, constrained),
    )
    return SchemaValidity.of(results, wall_s), results


class _Streamed:
    """One streamed reply: its text, and when each content chunk arrived."""

    def __init__(self) -> None:
        self.content = ""
        self.chunk_ms: list[float] = []
        self.finish_reason = ""
        self.completion_tokens = 0
        self.done = False
        self.refused = False  # 400: llguidance could not compile the schema


async def _stream(
    client: httpx2.AsyncClient, served: str, item: SchemaItem, constrained: bool
) -> _Streamed:
    request = body(served, item, constrained) | {
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    out = _Streamed()
    start = time.perf_counter()
    async with client.stream("POST", "/v1/chat/completions", json=request) as response:
        if response.status_code == 400:
            await response.aread()
            out.refused = True
            return out
        if response.status_code != 200:
            text = (await response.aread()).decode(errors="replace")
            raise RuntimeError(f"{item.id}: HTTP {response.status_code}: {text}")
        async for line in response.aiter_lines():
            if not line.startswith("data: "):
                continue
            payload = line[len("data: ") :]
            if payload == "[DONE]":
                out.done = True
                continue
            event = json.loads(payload)
            if "error" in event:
                raise RuntimeError(f"{item.id}: {event['error']}")
            if usage := event.get("usage"):
                out.completion_tokens = usage["completion_tokens"]
            for choice in event["choices"]:
                if text := choice["delta"].get("content"):
                    out.content += text
                    out.chunk_ms.append((time.perf_counter() - start) * 1000)
                out.finish_reason = choice.get("finish_reason") or out.finish_reason
    if not out.done:
        raise RuntimeError(f"{item.id}: the stream ended without [DONE]")
    return out


async def _closed_loop(
    client: httpx2.AsyncClient, served: str, items: Sequence[SchemaItem], constrained: bool
) -> list[tuple[SchemaItem, _Streamed]]:
    queue = list(reversed(items))
    done: list[tuple[SchemaItem, _Streamed]] = []

    async def one_client() -> None:
        while queue:
            item = queue.pop()
            done.append((item, await _stream(client, served, item, constrained)))

    await asyncio.gather(*(one_client() for _ in range(CONCURRENCY)))
    return done


def _side(replies: Sequence[tuple[SchemaItem, _Streamed]], wall_s: float) -> ThroughputSide:
    tokens = sum(r.completion_tokens for _, r in replies)
    ttft = [r.chunk_ms[0] for _, r in replies if r.chunk_ms]
    tpot = [
        (r.chunk_ms[-1] - r.chunk_ms[0]) / (r.completion_tokens - 1)
        for _, r in replies
        if r.completion_tokens > 1 and len(r.chunk_ms) > 1
    ]
    outcomes: dict[SchemaOutcome, int] = dict.fromkeys(get_args(SchemaOutcome), 0)
    for item, r in replies:
        outcomes["refused" if r.refused else label(item.schema, r.finish_reason, r.content)[0]] += 1
    return ThroughputSide(
        requests=len(replies),
        output_tokens=tokens,
        wall_s=wall_s,
        output_tok_s=tokens / wall_s,
        ttft=Latency(p50_ms=nearest_rank(ttft, 50), p99_ms=nearest_rank(ttft, 99)),
        tpot=Latency(p50_ms=nearest_rank(tpot, 50), p99_ms=nearest_rank(tpot, 99)),
        outcomes=outcomes,
    )


async def _throughput_side(
    key: str, items: Sequence[SchemaItem], constrained: bool, log: Path
) -> ThroughputSide:
    port = free_port()
    replies, wall_s, _ = await session(
        _launch(key, port, CONCURRENCY),
        port,
        log,
        lambda client, served: _closed_loop(client, served, items, constrained),
    )
    return _side(replies, wall_s)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Structured output evals for one model (Q6).")
    parser.add_argument("--model", choices=sorted(MODELS), default=DEFAULT_MODEL.key)
    parser.add_argument("--out", type=Path, required=True, help="a new results directory")
    parser.add_argument(
        "--throughput", action="store_true", help=f"{CONCURRENCY} clients instead of the eval"
    )
    args = parser.parse_args(argv)
    out: Path = args.out
    if (refused := refusal(out)) is not None:
        print(refused, file=sys.stderr)
        return 2
    spec = MODELS[args.model]
    env = environment(used_powermetrics=False, started=datetime.now(UTC))
    items = data.jsonschemabench()
    out.mkdir(parents=True, exist_ok=True)
    log = out / "server.log"

    if args.throughput:
        result = StructuredThroughput(
            model=spec.key,
            concurrency=CONCURRENCY,
            max_num_seqs=CONCURRENCY,
            max_tokens=MAX_TOKENS,
            constrained=asyncio.run(_throughput_side(spec.key, items, True, log)),
            free=asyncio.run(_throughput_side(spec.key, items, False, log)),
        )
        (out / "throughput.json").write_text(result.model_dump_json(indent=2) + "\n")
        summary = (
            f"output tok/s {result.constrained.output_tok_s:.1f} constrained,"
            f" {result.free.output_tok_s:.1f} free; TPOT p50"
            f" {result.constrained.tpot.p50_ms:.2f} and {result.free.tpot.p50_ms:.2f} ms"
        )
    else:
        constrained, constrained_items = asyncio.run(_validity(spec.key, items, True, log))
        free, free_items = asyncio.run(_validity(spec.key, items, False, log))
        port = free_port()
        required, tool_items = tool_calls.run(
            _launch(spec.key, port, 1), port, data.bfcl(), log, tool_choice="required"
        )
        result_ = StructuredResult(
            model=spec.key,
            repo=spec.repo,
            revision=spec.revision,
            dtype=spec.dtype,
            datasets={
                k: v for k, v in data.SHA256.items() if k in (*data.JSONSCHEMABENCH, *data.BFCL)
            },
            system_prompt=SYSTEM_PROMPT,
            max_tokens=MAX_TOKENS,
            chat_template_kwargs=CHAT_TEMPLATE_KWARGS,
            constrained=constrained,
            free=free,
            tools_required=required,
        )
        (out / "constrained_items.jsonl").write_text(
            "".join(i.model_dump_json() + "\n" for i in constrained_items)
        )
        (out / "free_items.jsonl").write_text(
            "".join(i.model_dump_json() + "\n" for i in free_items)
        )
        (out / "tool_items.jsonl").write_text(
            "".join(i.model_dump_json() + "\n" for i in tool_items)
        )
        (out / "structured.json").write_text(result_.model_dump_json(indent=2) + "\n")
        summary = (
            f"valid {constrained.valid}/{constrained.items} constrained,"
            f" {free.valid}/{free.items} free; BFCL required valid"
            f" {required.valid}/{required.items}"
        )
    ended = datetime.now(UTC).isoformat(timespec="seconds")
    (out / "env.json").write_text(
        env.model_copy(update={"ended": ended}).model_dump_json(indent=2) + "\n"
    )
    print(f"{spec.key}: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
