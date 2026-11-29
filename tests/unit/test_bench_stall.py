"""Workload C's stall: the longest gap of the rows that decode while the long prompt waits
for its first chunk, and their usual gap outside it (decision 0042)."""

import pytest
from bench.schema import Sent, Usage
from bench.stall import Stall, stall


def _sent(rid: str, sent_ms: float, chunks: list[float]) -> Sent:
    return Sent(
        id=rid,
        sent_unix=sent_ms / 1000,
        chunk_ms=tuple(c - sent_ms for c in chunks),
        end_ms=(chunks[-1] if chunks else sent_ms) - sent_ms + 1,
        usage=Usage(prompt_tokens=10, completion_tokens=len(chunks)),
        finish_reason="length",
        error=None,
    )


def test_only_rows_with_a_gap_across_the_wait_are_decoders() -> None:
    long = _sent("long", 1000, [1500, 1510])
    across = _sent("across", 800, [900, 920, 1600, 1620, 1640])
    before = _sent("before", 0, [100, 120, 140])
    after = _sent("after", 1550, [1700, 1720])
    s = stall([before, long, across, after], "long")
    assert s == Stall(long_ttft_ms=500, decoders=1, longest_gap_ms=680, usual_gap_ms=20)


def test_the_longest_gap_is_the_largest_over_every_decoder() -> None:
    long = _sent("long", 1000, [2000])
    one = _sent("one", 0, [990, 1010, 1300, 2100, 2110])
    two = _sent("two", 0, [500, 1900, 1910])
    s = stall([long, one, two], "long")
    assert s.decoders == 2
    assert s.longest_gap_ms == 1400
    assert s.usual_gap_ms == 10


def test_a_row_streaming_inside_the_wait_counts_its_longest_gap_there() -> None:
    long = _sent("long", 1000, [1500])
    s = stall([long, _sent("r", 0, [990, 1100, 1490, 1600])], "long")
    assert s.longest_gap_ms == 390


def test_with_no_decoder_there_is_no_gap() -> None:
    long = _sent("long", 1000, [1200])
    s = stall([long, _sent("early", 0, [10, 20])], "long")
    assert s == Stall(long_ttft_ms=200, decoders=0, longest_gap_ms=None, usual_gap_ms=None)


def test_a_long_prompt_with_no_chunk_is_refused() -> None:
    with pytest.raises(ValueError, match="no chunk"):
        stall([_sent("long", 0, [])], "long")
