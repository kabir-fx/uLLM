"""``ullm serve --fake``: the server as a process, on 127.0.0.1, with no model."""

import contextlib
import http.server
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx2
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from ullm.server.app import GRACEFUL_SHUTDOWN_S
from ullm.telemetry import events as ev
from ullm.telemetry.check import check_trace
from ullm.telemetry.trace import iter_frames


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def _serve(*args: str) -> tuple[subprocess.Popen[str], str]:
    port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "ullm.cli", "serve", "--fake", "--port", str(port), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15
    while True:
        try:
            httpx2.get(f"{base}/health")
            return server, base
        except httpx2.ConnectError:
            assert server.poll() is None, server.communicate()[0]
            assert time.monotonic() < deadline, "the server did not start"
            time.sleep(0.05)


def _stop(server: "subprocess.Popen[str]", timeout_s: float) -> str:
    """SIGINT, then wait; a server that does not stop is killed, so a failure leaks nothing."""
    server.send_signal(signal.SIGINT)
    try:
        return server.communicate(timeout=timeout_s)[0]
    except subprocess.TimeoutExpired:
        server.kill()
        server.communicate()
        raise


def _chat(base: str, max_tokens: int) -> httpx2.Response:
    return httpx2.post(
        f"{base}/v1/chat/completions",
        json={
            "model": "fake",
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": max_tokens,
        },
    )


def test_ullm_serve_fake_answers_then_stops_on_interrupt() -> None:
    server, base = _serve()
    try:
        health = httpx2.get(f"{base}/health")
        assert health.json()["alive"] is True
        models = httpx2.get(f"{base}/v1/models").json()
        assert [m["id"] for m in models["data"]] == ["fake"]
        reply = _chat(base, 3).json()
        assert reply["usage"]["completion_tokens"] == 3
    finally:
        out = _stop(server, 15)
    assert server.returncode == 0, out


def test_ullm_serve_passes_max_kv_slots_to_the_engine() -> None:
    # The fake model's max_model_len is 4096, so the engine refuses this budget at startup.
    limits = ["--max-num-seqs", "4", "--max-kv-slots", "4095"]
    run = subprocess.run(
        [sys.executable, "-m", "ullm.cli", "serve", "--fake", "--port", str(_free_port()), *limits],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode != 0
    assert "max_kv_slots 4095 is below max_model_len 4096" in run.stdout + run.stderr


def test_ullm_serve_passes_the_kv_pool_to_the_engine() -> None:
    # The fake runner has no KV bytes, so the engine refuses a pool in bytes at startup.
    run = subprocess.run(
        [sys.executable, "-m", "ullm.cli", "serve", "--fake", "--kv-pool-gib", "0.5"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode != 0
    assert "kv_pool_bytes is set, but runner fake has no kv_bytes_per_token" in (
        run.stdout + run.stderr
    )


def test_ullm_serve_passes_max_num_seqs_to_the_engine() -> None:
    run = subprocess.run(
        [sys.executable, "-m", "ullm.cli", "serve", "--fake", "--max-num-seqs", "0"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode != 0
    assert "max_num_seqs must be an int >= 1, got 0" in run.stdout + run.stderr


def test_an_open_tab_does_not_keep_ullm_serve_from_stopping_and_closing_its_recording(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.jsonl.gz"
    server, base = _serve("--record", str(path))
    first_frame = threading.Event()

    def tab() -> None:
        # The server cuts the stream when its graceful timeout ends.
        with (
            contextlib.suppress(httpx2.RemoteProtocolError),
            httpx2.stream("GET", f"{base}/telemetry/stream", timeout=None) as response,
        ):
            for line in response.iter_lines():
                if line.startswith("data: "):
                    first_frame.set()

    threading.Thread(target=tab, daemon=True).start()
    try:
        assert first_frame.wait(10)
        assert _chat(base, 3).status_code == 200
    finally:
        out = _stop(server, GRACEFUL_SHUTDOWN_S + 10)
    assert server.returncode == 0, out
    frames = list(iter_frames(path))
    assert check_trace(frames).problems == []
    assert [e.type for f in frames for e in f.events if isinstance(e, ev.ReqFinished)] == [
        "req.finished"
    ]


def test_ullm_serve_with_telemetry_off_has_no_stream_and_no_metrics() -> None:
    server, base = _serve("--telemetry", "off")
    try:
        assert httpx2.get(f"{base}/telemetry/stream").status_code == 404
        assert httpx2.get(f"{base}/metrics").status_code == 404
    finally:
        _stop(server, 15)


def test_ullm_serve_refuses_to_start_when_it_cannot_open_the_recording(tmp_path: Path) -> None:
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "ullm.cli",
            "serve",
            "--fake",
            "--port",
            str(_free_port()),
            *(
                "--record",
                str(tmp_path),
            ),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode != 0
    assert "Is a directory" in run.stdout + run.stderr


def test_ullm_serve_refuses_a_recording_with_telemetry_off(tmp_path: Path) -> None:
    run = subprocess.run(
        [
            *(sys.executable, "-m", "ullm.cli", "serve", "--fake", "--port", str(_free_port())),
            *("--telemetry", "off", "--record", str(tmp_path / "x.jsonl.gz")),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert (run.returncode, "--record needs --telemetry on" in run.stderr) == (2, True)


class _OtlpReceiver(http.server.ThreadingHTTPServer):
    """Takes OTLP/HTTP protobuf trace exports, as a collector does."""

    def __init__(self) -> None:
        self.requests: list[ExportTraceServiceRequest] = []
        self.content_types: list[str] = []
        receiver = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                assert self.path == "/v1/traces"
                body = self.rfile.read(int(self.headers["content-length"]))
                receiver.content_types.append(self.headers["content-type"])
                receiver.requests.append(ExportTraceServiceRequest.FromString(body))
                self.send_response(200)
                self.send_header("content-type", "application/x-protobuf")
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        super().__init__(("127.0.0.1", 0), Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


def test_ullm_serve_sends_its_spans_to_the_otlp_endpoint_and_flushes_them_on_exit() -> None:
    receiver = _OtlpReceiver()
    threading.Thread(target=receiver.serve_forever, daemon=True).start()
    try:
        server, base = _serve("--otlp-endpoint", receiver.url)
        try:
            assert _chat(base, 4).status_code == 200
        finally:
            out = _stop(server, 15)
        assert server.returncode == 0, out
    finally:
        receiver.shutdown()
    assert set(receiver.content_types) == {"application/x-protobuf"}
    names: list[str] = []
    for request in receiver.requests:
        for resource_spans in request.resource_spans:
            attributes = {a.key: a.value.string_value for a in resource_spans.resource.attributes}
            assert attributes["service.name"] == "ullm"
            assert attributes["service.instance.id"] == base.removeprefix("http://")
            names += [s.name for scope in resource_spans.scope_spans for s in scope.spans]
    assert sorted(names) == ["api.request", "engine.decode", "engine.prefill", "queue.wait"]
