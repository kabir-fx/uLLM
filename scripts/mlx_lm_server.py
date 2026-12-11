"""``mlx_lm.server`` with uvicorn's listen queue of 2048 (macOS caps it at ``kern.ipc.somaxconn``,
128), so it gets the same queue as ``ullm serve``. Takes ``mlx_lm.server``'s arguments, and
``--gpu-memory-utilization``.

``socketserver`` listens with a queue of 5, and ``mlx_lm.server`` has no flag for it. While the
server is busy, macOS refuses the connections past the queue: the first ``mlx-lm-batched-c8`` run
lost 4 requests that way (upstream candidate 3).

``--gpu-memory-utilization F`` sets MLX's memory and buffer-cache limits to F times the GPU's
recommended working set, as vllm-mlx's flag of that name does. ``mlx_lm.server`` sets neither, so
its freed buffers stay cached up to 1.5 times the working set: on a 16 GB Mac it reached 12.4 GB
and swapped (decision 0055, finding 17)."""

import argparse
import sys
from collections.abc import Callable
from http.server import ThreadingHTTPServer

import mlx.core as mx
from mlx_lm import server

LISTEN_QUEUE = 2048
# mlx-lm 0.32.2 leaves server.main unannotated.
serve: Callable[[], None] = server.main


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--gpu-memory-utilization", type=float)
    ours, theirs = parser.parse_known_args(sys.argv[1:])
    sys.argv[1:] = theirs
    if ours.gpu_memory_utilization is not None:
        working_set = int(mx.device_info()["max_recommended_working_set_size"])
        limit = int(working_set * ours.gpu_memory_utilization)
        mx.set_memory_limit(limit)
        mx.set_cache_limit(limit)
    # server.run and _run_http_server take this class as a default argument, bound at import.
    ThreadingHTTPServer.request_queue_size = LISTEN_QUEUE
    serve()


if __name__ == "__main__":
    main()
