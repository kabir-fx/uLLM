"""C3 v2: step plans reject shapes and types the runner must never see (decision 0008)."""

from typing import Any

import pytest

from ullm.runner.base import DecodePlan, PrefillPlan, Runner, mask_allows, mask_bytes


def test_prefill_needs_tokens_and_a_valid_start() -> None:
    assert PrefillPlan(seq=1, token_ids=(1, 2, 3), start=0, blocks=(0,)).sample
    with pytest.raises(ValueError, match="at least one token"):
        PrefillPlan(seq=1, token_ids=(), start=0, blocks=(0,))
    with pytest.raises(ValueError, match="non-negative"):
        PrefillPlan(seq=1, token_ids=(1,), start=-1, blocks=(0,))


def test_decode_needs_one_token_per_distinct_sequence() -> None:
    DecodePlan(seqs=(1, 2), token_ids=(5, 6), blocks=((0,), (1,)))
    with pytest.raises(ValueError, match="at least one sequence"):
        DecodePlan(seqs=(), token_ids=(), blocks=())
    with pytest.raises(ValueError, match="one input token per sequence"):
        DecodePlan(seqs=(1, 2), token_ids=(5,), blocks=((0,), (1,)))
    with pytest.raises(ValueError, match="appears twice"):
        DecodePlan(seqs=(1, 1), token_ids=(5, 6), blocks=((0,), (1,)))


def test_plans_are_immutable() -> None:
    plan = DecodePlan(seqs=(1,), token_ids=(5,), blocks=((0,),))
    with pytest.raises(AttributeError):
        plan.seqs = (2,)  # type: ignore[misc]


def test_runner_protocol_is_structural() -> None:
    class NotARunner:
        def info(self) -> None: ...

    assert not isinstance(NotARunner(), Runner)


@pytest.mark.parametrize("bad", [True, 6.5, "5", None])
def test_plans_refuse_token_ids_that_are_not_plain_ints(bad: Any) -> None:
    with pytest.raises(ValueError, match="int"):
        PrefillPlan(seq=1, token_ids=(5, bad), start=0, blocks=(0,))
    with pytest.raises(ValueError, match="int"):
        DecodePlan(seqs=(1,), token_ids=(bad,), blocks=((0,),))


@pytest.mark.parametrize("bad", [True, 0.0, "1"])
def test_plans_refuse_positions_and_ids_that_are_not_plain_ints(bad: Any) -> None:
    with pytest.raises(ValueError, match="int"):
        PrefillPlan(seq=1, token_ids=(5,), start=bad, blocks=(0,))
    with pytest.raises(ValueError, match="int"):
        PrefillPlan(seq=bad, token_ids=(5,), start=0, blocks=(0,))
    with pytest.raises(ValueError, match="int"):
        DecodePlan(seqs=(bad,), token_ids=(5,), blocks=((0,),))


@pytest.mark.parametrize("bad", [1, 0, None, "True"])
def test_prefill_refuses_a_sample_flag_that_is_not_a_bool(bad: Any) -> None:
    with pytest.raises(ValueError, match="bool"):
        PrefillPlan(seq=1, token_ids=(5, 6), start=0, blocks=(0,), sample=bad)


@pytest.mark.parametrize(
    "make",
    [list, lambda ids: range(ids[0], ids[0] + len(ids)), lambda ids: (i for i in ids)],
    ids=["list", "range", "generator"],
)
def test_plans_take_ids_and_seqs_only_as_tuples(make: Any) -> None:
    with pytest.raises(ValueError, match="tuple"):
        PrefillPlan(seq=1, token_ids=make((5, 6)), start=0, blocks=(0,))
    with pytest.raises(ValueError, match="tuple"):
        DecodePlan(seqs=make((1,)), token_ids=(5,), blocks=((0,),))
    with pytest.raises(ValueError, match="tuple"):
        DecodePlan(seqs=(1,), token_ids=make((5,)), blocks=((0,),))


def test_a_decode_needs_one_block_table_per_sequence() -> None:
    with pytest.raises(ValueError, match="one block table per sequence"):
        DecodePlan(seqs=(1, 2), token_ids=(5, 6), blocks=((0,),))


@pytest.mark.parametrize("bad", [True, 0.0, "1", None])
def test_plans_refuse_block_ids_that_are_not_plain_ints(bad: Any) -> None:
    with pytest.raises(ValueError, match="int"):
        PrefillPlan(seq=1, token_ids=(5,), start=0, blocks=(bad,))
    with pytest.raises(ValueError, match="int"):
        DecodePlan(seqs=(1,), token_ids=(5,), blocks=((bad,),))


@pytest.mark.parametrize("make", [list, lambda ids: (i for i in ids)], ids=["list", "generator"])
def test_plans_take_block_tables_only_as_tuples(make: Any) -> None:
    with pytest.raises(ValueError, match="tuple"):
        PrefillPlan(seq=1, token_ids=(5,), start=0, blocks=make((0,)))
    with pytest.raises(ValueError, match="tuple"):
        DecodePlan(seqs=(1,), token_ids=(5,), blocks=(make((0,)),))
    with pytest.raises(ValueError, match="tuple"):
        DecodePlan(seqs=(1,), token_ids=(5,), blocks=make(((0,),)))


def test_a_mask_is_one_bit_per_token_in_whole_32_bit_words() -> None:
    assert mask_bytes(1) == 4
    assert mask_bytes(32) == 4
    assert mask_bytes(33) == 8
    assert mask_bytes(151_936) == 18_992
    mask = bytes([0b0000_0100, 0, 0, 0b1000_0000])
    assert [t for t in range(32) if mask_allows(mask, t)] == [2, 31]


def test_a_prefill_mask_is_bytes_and_only_on_a_sampled_prefill() -> None:
    PrefillPlan(seq=1, token_ids=(5,), start=0, blocks=(0,), mask=b"\x01\0\0\0")
    with pytest.raises(ValueError, match="mask must be bytes"):
        PrefillPlan(seq=1, token_ids=(5,), start=0, blocks=(0,), mask=bytearray(4))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="sample"):
        PrefillPlan(seq=1, token_ids=(5,), start=0, blocks=(0,), sample=False, mask=bytes(4))


def test_decode_masks_are_none_or_one_per_sequence() -> None:
    DecodePlan(seqs=(1, 2), token_ids=(5, 6), blocks=((0,), (1,)))
    DecodePlan(seqs=(1, 2), token_ids=(5, 6), blocks=((0,), (1,)), masks=(None, bytes(4)))
    with pytest.raises(ValueError, match="one mask per sequence"):
        DecodePlan(seqs=(1, 2), token_ids=(5, 6), blocks=((0,), (1,)), masks=(None,))
    with pytest.raises(ValueError, match="tuple"):
        DecodePlan(seqs=(1,), token_ids=(5,), blocks=((0,),), masks=[None])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="mask must be bytes"):
        DecodePlan(seqs=(1,), token_ids=(5,), blocks=((0,),), masks=("x",))  # type: ignore[arg-type]
