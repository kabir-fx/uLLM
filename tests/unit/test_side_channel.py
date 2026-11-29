"""``scripts.side_channel`` (decision 0039): its scoring, and its whole protocol on the fake
server, where only the ``cached_tokens`` channel is real."""

import random
from typing import TYPE_CHECKING

import pytest
from scripts.side_channel import (
    CONDITIONS,
    WORDS,
    Probe,
    rows,
    run,
    secret,
    summary,
    threshold_ms,
    wilson,
)
from starlette.testclient import TestClient

from ullm.runner.base import RunnerInfo
from ullm.runner.fake_runner import FakeRunner, FakeTokenizer, Latency
from ullm.server.app import ServeConfig, create_app

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer


def test_wilson_matches_the_textbook_interval() -> None:
    # (p + z^2/2n -+ z sqrt(p(1-p)/n + z^2/4n^2)) / (1 + z^2/n), z = 1.96, by hand
    low, high = wilson(20, 40)
    assert (round(low, 3), round(high, 3)) == (0.352, 0.648)
    low, high = wilson(40, 40)
    assert (round(low, 3), round(high, 3)) == (0.912, 1.0)
    with pytest.raises(ValueError, match="no trials"):
        wilson(0, 0)


def _probe(kind: str, positive: bool, ttft_ms: float, cached: int = 0) -> Probe:
    return Probe("no salt", 32, kind, positive, ttft_ms, cached, 40)


def test_the_threshold_is_the_midpoint_of_the_calibration_medians() -> None:
    probes = [_probe("miss", False, t) for t in (90, 100, 400)] + [
        _probe("hit", True, t) for t in (10, 20, 30)
    ]
    assert threshold_ms([*probes, _probe("probe", True, 1000)]) == 60.0


def test_a_row_scores_each_guess_on_the_trials_only() -> None:
    calibration = [_probe("miss", False, 100), _probe("hit", True, 20)]  # threshold 60
    trials = [
        _probe("probe", True, 30, cached=32),  # both right
        _probe("probe", True, 80, cached=32),  # TTFT wrong
        _probe("probe", False, 90),  # both right
        _probe("probe", False, 70, cached=16),  # cached_tokens wrong
    ]
    (row,) = [r for r in rows([*calibration, *trials]) if r.condition == "no salt"]
    assert (row.trials, row.ttft_correct, row.cached_correct) == (4, 3, 3)
    assert (row.median_positive_ms, row.median_negative_ms) == (55.0, 80.0)


def test_the_protocol_reads_the_cached_tokens_channel_and_the_salt_closes_it() -> None:
    info = RunnerInfo(
        model_id="fake", vocab_size=300, eos_token_ids=frozenset({0}), max_model_len=1024
    )
    runner = FakeRunner(info, Latency(0.0, 0.0, 0.0, 0.0), sleep=lambda s: None)
    app = create_app(runner, FakeTokenizer(), ServeConfig(served_model="fake"), lambda e: None)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        probes = run(client, lengths=(32,), trials=6, calibration=2, seed=1)
    # FakeTokenizer makes a token of each byte, so a fresh secret can share its first block
    # with an earlier one: the fake shows the hits, not the misses.
    assert len(probes) == len(CONDITIONS) * (2 * 2 + 6)
    trials = [p for p in probes if p.kind == "probe"]
    sent = {
        c.name: [p.cached_tokens for p in trials if p.positive and p.condition == c.name]
        for c in CONDITIONS
    }
    # 32 words of three letters or more, each after a space: at least 8 full blocks shared
    assert all(len(v) == 3 and min(v) >= 128 for k, v in sent.items() if k != "different salts")
    assert all(p.cached_tokens == 0 for p in trials if p.condition == "different salts")
    assert all(p.cached_tokens > 0 for p in probes if p.kind == "hit")
    (salted,) = [r for r in rows(probes) if r.condition == "different salts"]
    assert salted.cached_correct == 3  # never a hit: right only on the three it was not sent
    (line,) = [x for x in summary(rows(probes)).splitlines() if x.startswith("| different")]
    assert "| 3/6 = 0.50 [0.19, 0.81] |" in line  # the cached_tokens column, Wilson by hand


@pytest.mark.mlx
def test_a_secret_of_n_words_is_n_tokens_for_the_pinned_tokenizer(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]",
) -> None:
    tokenizer = mlx_loaded[1].wrapped
    assert [w for w in WORDS if len(tokenizer.encode(" " + w)) != 1] == []
    assert len(tokenizer.encode(secret(random.Random(0), 256))) == 256
