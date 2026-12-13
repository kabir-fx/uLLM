"""``bench.target.ready``: a target is ready when it answers ``/health`` and lists its models."""

import asyncio

import httpx2
import pytest
from bench.target import ready


def _client(models_503: int) -> httpx2.AsyncClient:
    """A router whose ``/health`` passes at once and whose ``/v1/models`` answers 503 for its
    first ``models_503`` calls, as while no replica is healthy yet."""
    left = models_503

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal left
        if request.url.path == "/health":
            return httpx2.Response(200, json={"replicas": []})
        if left > 0:
            left -= 1
            return httpx2.Response(503, json={"error": {"code": "no_replica"}})
        return httpx2.Response(200, json={"data": [{"id": "m"}]})

    return httpx2.AsyncClient(base_url="http://t", transport=httpx2.MockTransport(handle))


def test_ready_waits_until_the_models_list_answers() -> None:
    assert asyncio.run(ready(_client(models_503=2), None, timeout_s=10, model=None)) == "m"


def test_a_models_list_that_never_answers_times_out() -> None:
    with pytest.raises(SystemExit, match="not ready"):
        asyncio.run(ready(_client(models_503=1_000), None, timeout_s=0.6, model=None))
