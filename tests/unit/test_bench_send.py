"""B1 and rule 7: what the load generator sends, and how it records a reply it cannot read
(decision 0013)."""

import asyncio
import json

import httpx2
import pytest
from bench.loadgen import Reply, recorded_loop, send
from bench.schema import COMMON_FIELDS, Message, TraceRequest, Usage, WorkloadRequest

REQUEST = WorkloadRequest(
    id="a-000",
    messages=(Message(role="user", content="hi"),),
    max_tokens=7,
    prompt_tokens=9,
)
KWARGS = {"enable_thinking": False}
GOOD = (
    'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
    'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":1}}\n\n'
    "data: [DONE]\n\n"
)


def _send(
    stream: str, extra_body: dict[str, object] | None = None
) -> tuple[Reply, list[dict[str, object]]]:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, text=stream)

    async def main() -> Reply:
        transport = httpx2.MockTransport(handler)
        async with httpx2.AsyncClient(base_url="http://target", transport=transport) as client:
            reply, _ = await send(
                client, "served-model", REQUEST, KWARGS, extra_body=extra_body or {}
            )
            return reply

    return asyncio.run(main()), bodies


def test_every_target_gets_one_request_body() -> None:
    reply, bodies = _send(GOOD)
    assert reply.outcome_error() is None
    assert bodies == [
        {
            "model": "served-model",
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 7,
            "temperature": 0.0,
            "stream": True,
            "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": False},
        }
    ]


def test_extra_body_fields_join_the_one_request_body() -> None:
    _, bodies = _send(GOOD, {"seed": 0})
    _, plain = _send(GOOD)
    assert bodies == [{**plain[0], "seed": 0}]


@pytest.mark.parametrize("field", COMMON_FIELDS)
def test_extra_body_cannot_replace_a_field_every_target_gets(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        _send(GOOD, {field: 1})


def test_common_fields_name_the_whole_request_body() -> None:
    _, bodies = _send(GOOD)
    assert set(bodies[0]) == set(COMMON_FIELDS)


def test_a_payload_that_is_not_json_fails_the_request() -> None:
    reply, _ = _send('data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: {not json\n\n')
    assert reply.outcome_error() is not None
    assert "not json" in (reply.outcome_error() or "")


def test_usage_without_completion_tokens_fails_the_request() -> None:
    reply, _ = _send('data: {"choices":[],"usage":{"prompt_tokens":9}}\n\ndata: [DONE]\n\n')
    assert reply.usage is None
    assert reply.outcome_error() is not None


def test_a_json_payload_of_the_wrong_shape_fails_the_request() -> None:
    reply, _ = _send('data: {"choices":[{"delta":null}]}\n\ndata: [DONE]\n\n')
    assert reply.outcome_error() is not None


TRACE_REQUEST = TraceRequest(
    id="d-s1-t2",
    session=1,
    turn=2,
    offset_s=0.5,
    messages=(
        {"role": "system", "content": [{"type": "text", "text": "you are an agent"}]},
        {"role": "user", "content": "list files"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "ls", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "README.md"},
    ),
    tools=({"type": "function", "function": {"name": "ls", "parameters": {"type": "object"}}},),
    tool_choice="auto",
    max_tokens=256,
    prompt_tokens=120,
)


def test_a_trace_request_sends_its_prompt_fields_verbatim_with_the_common_fields() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, text=GOOD)

    async def main() -> None:
        transport = httpx2.MockTransport(handler)
        async with httpx2.AsyncClient(base_url="http://target", transport=transport) as client:
            await send(client, "served-model", TRACE_REQUEST, KWARGS, extra_body={})

    asyncio.run(main())
    assert bodies == [
        {
            "model": "served-model",
            "messages": json.loads(json.dumps(TRACE_REQUEST.messages)),
            "tools": json.loads(json.dumps(TRACE_REQUEST.tools)),
            "tool_choice": "auto",
            "max_tokens": 256,
            "temperature": 0.0,
            "stream": True,
            "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": False},
        }
    ]


def test_the_cached_tokens_of_the_usage_chunk_are_kept() -> None:
    reply, _ = _send(
        'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":1,'
        '"prompt_tokens_details":{"cached_tokens":8}}}\n\ndata: [DONE]\n\n'
    )
    assert reply.usage == Usage(prompt_tokens=9, completion_tokens=1, cached_tokens=8)


def test_a_usage_chunk_without_details_has_no_cached_tokens() -> None:
    reply, _ = _send(GOOD)
    assert reply.usage == Usage(prompt_tokens=9, completion_tokens=1, cached_tokens=None)


def test_the_recorded_loop_sends_each_request_at_its_offset_without_waiting() -> None:
    sent_at: dict[str, float] = {}
    gate = asyncio.Event()

    async def main() -> list[str]:
        start = asyncio.get_running_loop().time()

        async def handler(request: httpx2.Request) -> httpx2.Response:
            body = json.loads(request.content)
            sent_at[body["messages"][-1]["content"]] = asyncio.get_running_loop().time() - start
            if len(sent_at) < 3:
                await gate.wait()  # the first replies stay open: the loop must not wait
            gate.set()
            return httpx2.Response(200, text=GOOD)

        requests = [
            TRACE_REQUEST.model_copy(
                update={
                    "id": f"r{i}",
                    "offset_s": off,
                    "messages": ({"role": "user", "content": f"r{i}"},),
                }
            )
            for i, off in ((2, 0.2), (0, 0.0), (1, 0.1))
        ]
        transport = httpx2.MockTransport(handler)
        async with httpx2.AsyncClient(base_url="http://target", transport=transport) as client:
            done = await recorded_loop(client, "m", requests, KWARGS, extra_body={})
        return [s.id for s in done]

    order = asyncio.run(main())
    assert order == ["r2", "r0", "r1"]
    for i, off in ((0, 0.0), (1, 0.1), (2, 0.2)):
        assert off <= sent_at[f"r{i}"] < off + 0.08
