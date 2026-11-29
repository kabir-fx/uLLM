"""KV memory from a recording (decision 0042): each row's context, E8's waste in the pool,
and the working tensor's padding, checked against each step's own KV token count."""

from typing import Literal

import pytest
from bench.memory import DecodeMoment, PoolMoment, walk

from ullm.telemetry import events as ev


def _arrived(rid: str, prompt: int) -> ev.ReqArrived:
    return ev.ReqArrived(t=0, rid=rid, prompt_tokens=prompt, max_tokens=100)


def _step(kind: Literal["prefill", "decode"], rids: list[str], tokens: int, kv: int) -> ev.Step:
    return ev.Step(
        t=1,
        n=1,
        kind=kind,
        rids=rids,
        tokens=tokens,
        ms=1,
        waiting=0,
        running=len(rids),
        kv_tokens=kv,
    )


def _snapshot(states: list[int]) -> ev.KvSnapshot:
    return ev.KvSnapshot.build(1, ["a", "b"], bytes(states))


def test_rows_hold_their_prompt_after_prefill_and_one_more_token_each_decode() -> None:
    events: list[ev.Event] = [
        _arrived("a", 20),
        _step("prefill", ["a"], 20, 20),
        _arrived("b", 300),
        _step("prefill", ["b"], 300, 320),
        _step("decode", ["a", "b"], 2, 322),
    ]
    decodes, _ = walk(events, block_size=16)
    # The longest row holds 301 tokens, so the working tensor has 512 slots a row.
    assert decodes == [DecodeMoment(rows=2, tokens=322, padded_slots=2 * 512)]


def test_a_snapshot_counts_blocks_and_each_rows_empty_last_block_slots() -> None:
    events: list[ev.Event] = [
        _arrived("a", 20),
        _step("prefill", ["a"], 20, 20),
        _arrived("b", 32),
        _step("prefill", ["b"], 32, 52),
        _snapshot([0, 1, 1, 2, 3, 3, 4]),
    ]
    _, pools = walk(events, block_size=16)
    # a: 20 tokens, 12 empty slots in its second block; b: 32 tokens, none.
    assert pools == [PoolMoment(in_use=4, cached=2, empty_slots=12)]


def test_a_cached_prefix_still_counts_in_the_rows_context() -> None:
    # The step prefills 4 of 36 tokens; the row's KV holds all 36.
    events: list[ev.Event] = [_arrived("a", 36), _step("prefill", ["a"], 4, 36)]
    walk(events, block_size=16)


def test_ended_and_preempted_rows_leave_and_a_resumed_row_holds_its_context() -> None:
    events: list[ev.Event] = [
        _arrived("a", 10),
        _arrived("b", 10),
        _step("prefill", ["a"], 10, 10),
        _step("prefill", ["b"], 10, 20),
        _step("decode", ["a", "b"], 2, 22),
        ev.ReqPreempted(t=2, rid="b", completion_tokens=2, blocks_freed=1),
        ev.ReqAborted(t=2, rid="a", reason="client_disconnect", completion_tokens=2),
        # b resumes with its prompt and both sampled tokens: 12 tokens in KV.
        _step("prefill", ["b"], 12, 12),
        _step("decode", ["b"], 1, 13),
    ]
    decodes, _ = walk(events, block_size=16)
    assert decodes[-1] == DecodeMoment(rows=1, tokens=13, padded_slots=256)


def test_a_step_whose_kv_count_disagrees_with_the_rows_is_refused() -> None:
    events: list[ev.Event] = [
        _arrived("a", 20),
        _step("prefill", ["a"], 20, 20),
        _step("decode", ["a"], 1, 22),
    ]
    with pytest.raises(ValueError, match="kv_tokens"):
        walk(events, block_size=16)


@pytest.mark.mlx
def test_the_working_tensor_grows_in_the_runners_steps() -> None:
    from bench.memory import WORKING_STEP

    from ullm.runner.kv.batch import STEP

    assert WORKING_STEP == STEP
