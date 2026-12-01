"""``ullm serve``'s flags become the engine's config (decisions 0020, 0035, 0037 and 0049), and
``--max-model-len`` the runner's (decision 0053)."""

from typing import Any

import pytest
import uvicorn

from ullm import cli
from ullm.runner.base import Runner
from ullm.server.app import ServeConfig


def _built(monkeypatch: pytest.MonkeyPatch, *flags: str) -> tuple[Runner, ServeConfig]:
    built: list[tuple[Runner, ServeConfig]] = []

    def create_app(
        runner: Any, tokenizer: Any, config: ServeConfig, emit: Any, grammars: Any, tracer: Any
    ) -> None:
        assert grammars is None  # the fake's text is never JSON, so it refuses structured output
        assert tracer is None  # no --otlp-endpoint, no spans (0052)
        built.append((runner, config))

    monkeypatch.setattr(cli, "create_app", create_app)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: None)
    assert cli.main(["serve", "--fake", *flags]) == 0
    (one,) = built
    return one


def _config(monkeypatch: pytest.MonkeyPatch, *flags: str) -> ServeConfig:
    return _built(monkeypatch, *flags)[1]


def test_max_model_len_caps_the_runners_context(monkeypatch: pytest.MonkeyPatch) -> None:
    runner, _ = _built(monkeypatch, "--max-model-len", "64")
    assert runner.info().max_model_len == 64
    runner, _ = _built(monkeypatch)
    assert runner.info().max_model_len == cli.SIM_INFO.max_model_len


@pytest.mark.parametrize("value", ["0", "-1"])
def test_max_model_len_is_positive(
    value: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: None)
    with pytest.raises(SystemExit) as refused:
        cli.main(["serve", "--fake", "--max-model-len", value])
    assert refused.value.code == 2
    assert "--max-model-len" in capsys.readouterr().err


def test_max_model_len_is_at_most_the_models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: None)
    longer = str(cli.SIM_INFO.max_model_len + 1)
    with pytest.raises(ValueError, match="the model's 4096"):
        cli.main(["serve", "--fake", "--max-model-len", longer])


def test_kv_pool_gib_is_binary_gigabytes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _config(monkeypatch, "--kv-pool-gib", "0.5").engine.kv_pool_bytes == 2**29


def test_without_kv_pool_gib_the_pool_follows_the_slot_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _config(monkeypatch).engine.kv_pool_bytes is None


def test_the_prefix_cache_is_on_unless_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _config(monkeypatch).engine.prefix_cache
    assert not _config(monkeypatch, "--prefix-cache", "off").engine.prefix_cache


@pytest.mark.parametrize(
    "endpoint",
    [
        "127.0.0.1:4318",
        "ftp://127.0.0.1:4318",
        "http://",
        "http://127.0.0.1:4318/v1/traces",
        "http://127.0.0.1:4318?x=1",
        "http://127.0.0.1:4318?",
        "http://127.0.0.1:4318#x",
        "http://user:pw@127.0.0.1:4318",
    ],
)
def test_otlp_endpoint_must_be_a_collectors_base_url(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same rule as the router's (decision 0052): the server must not start with spans
    going nowhere."""
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: None)
    with pytest.raises(SystemExit) as refused:
        cli.main(["serve", "--fake", "--otlp-endpoint", endpoint])
    assert refused.value.code == 2
