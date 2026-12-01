"""Tool-call validity on BFCL through ``ullm serve`` (Q6, decision 0047): one request at a
time, greedy, thinking off, with the GSM8K run's cap. A reply is valid when it has a call, no
block the server returned as content, and every call's arguments match its tool's schema."""

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import httpx2
from evals.data import ToolItem
from evals.exact_match import CHAT_TEMPLATE_KWARGS, MAX_TOKENS
from evals.schema import Call, ToolCallValidity, ToolItemResult, ToolOutcome
from evals.serve import session
from jsonschema import Draft202012Validator

from ullm.server.tools import Malformed, ToolCallParser

ToolChoice = Literal["auto", "required"]


def outcome(
    tools: Sequence[dict[str, Any]], calls: Sequence[Call], content: str | None
) -> tuple[ToolOutcome, tuple[str, ...]]:
    """The reply's outcome, and why each call off its schema broke it."""
    functions = {t["function"]["name"]: t["function"] for t in tools}
    # The server's own parser, run again on the content, names a block it did not accept.
    parser = ToolCallParser(
        {n: frozenset(f["parameters"].get("required", ())) for n, f in functions.items()}
    )
    pieces = [*parser.feed(content or ""), *parser.end()]
    if broken := [p for p in pieces if isinstance(p, Malformed)]:
        return broken[0].reason, ()
    if not calls:
        return "no_call", ()
    errors = tuple(
        f"{c.name}: {e.message}"
        for c in calls
        for e in Draft202012Validator(functions[c.name]["parameters"]).iter_errors(
            json.loads(c.arguments)
        )
    )
    return ("off_schema" if errors else "valid"), errors


async def ask(
    client: httpx2.AsyncClient, served: str, item: ToolItem, tool_choice: ToolChoice = "auto"
) -> ToolItemResult:
    response = await client.post(
        "/v1/chat/completions",
        json={
            "model": served,
            "messages": list(item.messages),
            "tools": list(item.tools),
            "max_tokens": MAX_TOKENS,
            "temperature": 0.0,
            "chat_template_kwargs": CHAT_TEMPLATE_KWARGS,
        }
        # M6-T2's runs sent no tool_choice; auto is the default, so they still compare.
        | ({} if tool_choice == "auto" else {"tool_choice": tool_choice}),
    )
    response.raise_for_status()
    reply = response.json()
    choice = reply["choices"][0]
    message = choice["message"]
    calls = tuple(
        Call(name=c["function"]["name"], arguments=c["function"]["arguments"])
        for c in message.get("tool_calls", ())
    )
    got, errors = outcome(item.tools, calls, message["content"])
    return ToolItemResult(
        id=item.id,
        outcome=got,
        calls=calls,
        errors=errors,
        finish_reason=choice["finish_reason"],
        completion_tokens=reply["usage"]["completion_tokens"],
        content=message["content"],
    )


async def ask_all(
    client: httpx2.AsyncClient,
    served: str,
    items: Sequence[ToolItem],
    tool_choice: ToolChoice = "auto",
) -> list[ToolItemResult]:
    return [await ask(client, served, item, tool_choice) for item in items]


async def _run(
    launch: str, port: int, items: Sequence[ToolItem], log: Path, tool_choice: ToolChoice
) -> tuple[ToolCallValidity, list[ToolItemResult]]:
    results, wall_s, _ = await session(
        launch, port, log, lambda client, served: ask_all(client, served, items, tool_choice)
    )
    return ToolCallValidity.of(results, wall_s), results


def run(
    launch: str, port: int, items: Sequence[ToolItem], log: Path, tool_choice: ToolChoice = "auto"
) -> tuple[ToolCallValidity, list[ToolItemResult]]:
    """Start the server from ``launch``, ask it every item in order, and stop it. Any failed
    request stops the run: a score over fewer items would mislead. ``required`` makes the
    server enforce a call (decision 0049)."""
    return asyncio.run(_run(launch, port, items, log, tool_choice))
