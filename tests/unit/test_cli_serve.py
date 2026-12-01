"""``ullm serve``'s flags become the engine's config (decisions 0020, 0035, 0037 and 0049)."""

from typing import Any

import pytest
import uvicorn

from ullm import cli
from ullm.server.app import ServeConfig


def _config(monkeypatch: pytest.MonkeyPatch, *flags: str) -> ServeConfig:
    built: list[ServeConfig] = []

    def create_app(
        runner: Any, tokenizer: Any, config: ServeConfig, emit: Any, grammars: Any, tracer: Any
    ) -> None:
        assert grammars is None  # the fake's text is never JSON, so it refuses structured output
        assert tracer is None  # no --otlp-endpoint, no spans (0051)
        built.append(config)

    monkeypatch.setattr(cli, "create_app", create_app)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: None)
    assert cli.main(["serve", "--fake", *flags]) == 0
    (config,) = built
    return config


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
    """The same rule as the router's (decision 0051): the server must not start with spans
    going nowhere."""
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: None)
    with pytest.raises(SystemExit) as refused:
        cli.main(["serve", "--fake", "--otlp-endpoint", endpoint])
    assert refused.value.code == 2
