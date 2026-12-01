"""Decision 0051: workload D's report groups replies by turn, takes the cache's share of the
prompt tokens from usage, and times only replies whose first output is text."""

from bench.schema import Sent, Usage
from bench.turns import BUCKETS, TurnRow, per_turn


def _sent(
    rid: str, prompt: int, cached: int | None, ttft: float | None, error: str | None = None
) -> Sent:
    return Sent(
        id=rid,
        sent_unix=0.0,
        chunk_ms=() if ttft is None else (ttft, ttft + 10),
        end_ms=100.0,
        usage=None
        if error
        else Usage(prompt_tokens=prompt, completion_tokens=2, cached_tokens=cached),
        finish_reason="stop",
        error=error,
    )


TURNS = {"s1-t1": 1, "s2-t1": 1, "s1-t2": 2, "s1-t3": 3, "s1-t9": 9, "s1-t25": 25}


def test_rows_pool_each_bucket_and_end_with_every_turn() -> None:
    sent = [
        _sent("s1-t1", 1000, 0, 50.0),
        _sent("s2-t1", 1000, 0, 70.0),
        _sent("s1-t2", 2000, 1000, 30.0),
        _sent("s1-t3", 3000, 2000, None),  # opened with a tool call: no text to time
        _sent("s1-t25", 4000, 3000, 20.0),
    ]
    rows = per_turn(sent, TURNS)
    assert [r.turns for r in rows] == ["1", "2-4", "20+", "all"]
    first, middle, late, every = rows
    assert first == TurnRow(
        "1",
        requests=2,
        failed=0,
        prompt_mean=1000,
        cached_share=0.0,
        ttft_p50=50.0,
        ttft_p99=70.0,
        timed=2,
    )
    assert middle == TurnRow(
        "2-4",
        requests=2,
        failed=0,
        prompt_mean=2500,
        cached_share=0.6,
        ttft_p50=30.0,
        ttft_p99=30.0,
        timed=1,
    )
    assert late.cached_share == 0.75
    assert (every.requests, every.timed) == (5, 4)
    assert every.cached_share == 6000 / 11000


def test_a_target_that_does_not_report_cached_tokens_has_no_share() -> None:
    (row, _) = per_turn([_sent("s1-t1", 1000, None, 50.0)], TURNS)
    assert row.cached_share is None


def test_a_failed_request_is_counted_and_left_out_of_every_figure() -> None:
    (row, _) = per_turn(
        [_sent("s1-t1", 1000, 0, 50.0), _sent("s2-t1", 0, None, None, "boom")], TURNS
    )
    assert (row.requests, row.failed, row.prompt_mean, row.timed) == (2, 1, 1000, 1)


def test_the_buckets_cover_every_turn_from_one_once() -> None:
    for turn in range(1, 200):
        assert sum(lo <= turn <= (hi or turn) for _, lo, hi in BUCKETS) == 1
