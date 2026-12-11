"""The benchmarks hold ``mlx_lm.server`` to a share of the GPU's working set, as vllm-mlx's
``--gpu-memory-utilization`` does (decision 0055, finding 17)."""

import sys

import pytest

pytestmark = pytest.mark.mlx


def _limits_seen_by_serve(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> dict[str, object]:
    import mlx.core as mx
    from scripts import mlx_lm_server

    seen: dict[str, object] = {}

    def serve() -> None:
        memory = mx.set_memory_limit(0)
        cache = mx.set_cache_limit(0)
        mx.set_memory_limit(memory)
        mx.set_cache_limit(cache)
        seen.update(memory=memory, cache=cache, argv=list(sys.argv))

    original = (mx.set_memory_limit(0), mx.set_cache_limit(0))
    mx.set_memory_limit(original[0])
    mx.set_cache_limit(original[1])
    monkeypatch.setattr(mlx_lm_server, "serve", serve)
    monkeypatch.setattr(sys, "argv", ["mlx_lm_server.py", *argv])
    try:
        mlx_lm_server.main()
    finally:
        mx.set_memory_limit(original[0])
        mx.set_cache_limit(original[1])
    seen["original"] = original
    return seen


def test_gpu_memory_utilization_caps_mlx_memory_and_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    import mlx.core as mx

    seen = _limits_seen_by_serve(
        monkeypatch, ["--model", "m", "--gpu-memory-utilization", "0.6", "--port", "1"]
    )
    limit = int(int(mx.device_info()["max_recommended_working_set_size"]) * 0.6)
    assert seen["memory"] == limit
    assert seen["cache"] == limit
    assert seen["argv"] == ["mlx_lm_server.py", "--model", "m", "--port", "1"]


def test_without_the_flag_mlx_keeps_its_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _limits_seen_by_serve(monkeypatch, ["--model", "m"])
    assert (seen["memory"], seen["cache"]) == seen["original"]
    assert seen["argv"] == ["mlx_lm_server.py", "--model", "m"]
