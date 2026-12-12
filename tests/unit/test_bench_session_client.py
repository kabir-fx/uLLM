"""The session reuses a connection only while no server can have closed it (decision 0055,
finding 18): at 5 s against uvicorn's 5 s, one request went out on a connection the server
was closing, and failed with ReadError 0.75 ms later."""

import inspect

import uvicorn
from bench import session


def test_the_client_drops_idle_connections_before_uvicorn_closes_them() -> None:
    server_s = inspect.signature(uvicorn.Config).parameters["timeout_keep_alive"].default
    client = session.target_client(8000)
    expiry = client._transport._pool._keepalive_expiry  # type: ignore[attr-defined]
    assert expiry is not None
    assert expiry <= server_s / 2
