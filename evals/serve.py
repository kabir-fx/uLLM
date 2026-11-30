"""One ``ullm serve`` process for one eval part (decision 0036): start it, wait until it is
ready, time the part's requests, read the server's peak memory, and stop it."""

import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx2
from bench.conditions import footprint
from bench.target import Target, ready

READY_TIMEOUT_S = 300.0


async def session[T](
    launch: str, port: int, log: Path, work: Callable[[httpx2.AsyncClient, str], Awaitable[T]]
) -> tuple[T, float, int | None]:
    """``work``'s result, its wall time in seconds, and the server's peak footprint in bytes
    (None when it could not be read). A failed request stops the server and raises."""
    with log.open("ab") as out:
        target = Target(launch, out)
        try:
            async with httpx2.AsyncClient(
                base_url=f"http://127.0.0.1:{port}", timeout=None
            ) as client:
                served = await ready(client, target, READY_TIMEOUT_S, None)
                start = time.perf_counter()
                result = await work(client, served)
                wall_s = time.perf_counter() - start
            memory = footprint(target.proc.pid)
        finally:
            target.stop()
    return result, wall_s, None if memory is None else memory[1]
