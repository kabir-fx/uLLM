"""``scripts.kv_layouts`` times KV layouts that do the same work: from one prefilled KV, every
candidate decodes the same greedy tokens at one row, and the split attention of candidate C
equals one fused attention over the whole context (E9, M3-T2)."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from scripts import kv_layouts

    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

pytestmark = pytest.mark.mlx
# a2's pool for these cells (the largest, 3 rows of 64 tokens and 18 steps, takes 19 blocks).
# The spike's 2,304 blocks are 4.2 GB on Qwen3-0.6B; with the model that is past the CI
# runner's 5.0 GB GPU working set, and each a2 step there took 3 to 7 s.
POOL = 32


def test_each_candidate_and_cell_is_timed_and_reported(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]",
) -> None:
    from bench import conditions
    from scripts import kv_layouts

    runner, tokenizer = mlx_loaded
    tokens = kv_layouts.long_prompt(tokenizer, 64 + 1)
    source = kv_layouts.prefill(runner.model, tokens)
    cells, joins = kv_layouts.measure(
        kv_layouts.InProcess(runner.model, tokens, source, pool_blocks=POOL),
        rows=(1, 2, 3),
        contexts=(40, 64),
        warmup=1,
        steps=17,
        rounds=2,
    )
    assert {(c.rows, c.context, c.candidate) for c in cells} == {
        (r, t, k) for r in (1, 2, 3) for t in (40, 64) for k in kv_layouts.CANDIDATES
    }
    assert all(len(c.mean_ms) == 2 and min(c.mean_ms) > 0 for c in cells)
    assert all(c.same_tokens for c in cells if c.rows == 1)
    assert {(j.rows, j.context, j.candidate) for j in joins} == {
        (r, t, k) for r in (2, 3) for t in (40, 64) for k in ("e7", "b")
    }
    attention = kv_layouts.measure_attention(
        prefixes=(64,), rows=2, tail=16, heads=4, kv_heads=2, dim=8, layers=2, rounds=1
    )
    report = kv_layouts.report(
        kv_layouts.KVLayouts(
            env=conditions.environment(used_powermetrics=False, started=datetime.now(UTC)),
            model="m",
            warmup=1,
            steps=17,
            rounds=2,
            cells=cells,
            joins=joins,
            attention=attention,
        )
    )
    assert "| 3 | 64 |" in report
    assert "## Candidate C" in report


def test_candidates_that_disagree_at_one_row_are_refused(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]", monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import kv_layouts

    runner, tokenizer = mlx_loaded
    tokens = kv_layouts.long_prompt(tokenizer, 33)
    source = kv_layouts.prefill(runner.model, tokens)
    real = kv_layouts.decode
    calls: list[None] = []

    def second_is_off_by_one(
        model: object, caches: list[object], first: list[int], warmup: int, steps: int
    ) -> tuple[list[list[int]], list[float]]:
        out, ms = real(model, caches, first, warmup, steps)
        calls.append(None)
        shift = 1 if len(calls) == 2 else 0
        return [[t + shift for t in row] for row in out], ms

    monkeypatch.setattr(kv_layouts, "decode", second_is_off_by_one)
    with pytest.raises(RuntimeError, match="different tokens"):
        kv_layouts.measure(
            kv_layouts.InProcess(runner.model, tokens, source, pool_blocks=POOL),
            rows=(1,),
            contexts=(32,),
            warmup=1,
            steps=3,
            rounds=1,
        )


@pytest.mark.parametrize("kind", ["a", "a2", "b"])
def test_a_candidate_fetches_the_padded_batch_that_e7_fetches(
    kind: "kv_layouts.Candidate",
) -> None:
    import mlx.core as mx
    from scripts import kv_layouts

    heads, dim, longest = 2, 4, 37
    mx.random.seed(0)
    source = [
        (mx.random.normal((1, heads, longest, dim)), mx.random.normal((1, heads, longest, dim)))
        for _ in range(2)
    ]
    lengths = [37, 20, 16, 1]
    e7 = kv_layouts.build("e7", source, lengths, pool_blocks=POOL)
    other = kv_layouts.build(kind, source, lengths, pool_blocks=POOL)
    for step in range(20):
        new_k = mx.random.normal((len(lengths), heads, 1, dim))
        new_v = mx.random.normal((len(lengths), heads, 1, dim))
        for want_layer, got_layer in zip(e7, other, strict=True):
            assert mx.array_equal(want_layer.offset, got_layer.offset)
            want_mask, got_mask = want_layer.make_mask(1), got_layer.make_mask(1)
            assert mx.array_equal(want_mask, got_mask), step
            want = want_layer.update_and_fetch(new_k, new_v)
            got = got_layer.update_and_fetch(new_k, new_v)
            assert mx.array_equal(want[0], got[0]), step
            assert mx.array_equal(want[1], got[1]), step
    if kind == "b":
        for want_layer, got_layer in zip(e7, other, strict=True):
            for i, n in enumerate(got_layer.lengths):
                start = int(want_layer.pads[i].item())
                full = n - n % kv_layouts.BLOCK
                for table, held in (
                    (got_layer.tables_k, want_layer.keys),
                    (got_layer.tables_v, want_layer.values),
                ):
                    stored = mx.concatenate(table[i], axis=1)
                    assert mx.array_equal(stored, held[i, :, start : start + full, :]), i


def test_a2_holds_the_pool_it_is_given() -> None:
    import mlx.core as mx
    from scripts import kv_layouts

    source = [(mx.zeros((1, 2, 16, 4)), mx.zeros((1, 2, 16, 4)))]
    (layer,) = kv_layouts.build("a2", source, [16, 1], pool_blocks=3)
    assert layer.pool_k.shape[0] == layer.pool_v.shape[0] == 3 * kv_layouts.BLOCK
    with pytest.raises(ValueError, match="the pool is full"):
        layer.update_and_fetch(mx.zeros((2, 2, 1, 4)), mx.zeros((2, 2, 1, 4)))


def test_b_copies_each_filled_block_inside_the_step_that_fills_it(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]",
) -> None:
    from scripts import kv_layouts

    runner, tokenizer = mlx_loaded
    tokens = kv_layouts.long_prompt(tokenizer, 41)
    source = kv_layouts.prefill(runner.model, tokens)
    lengths = [40, 33]
    caches = kv_layouts.build("b", source, lengths, pool_blocks=POOL)
    for steps in range(1, 18):
        kv_layouts.decode(runner.model, caches, [tokens[n] for n in lengths], 0, 1)
        for cache in caches:
            assert cache.pending == [], steps
            assert [len(t) for t in cache.tables_k] == [(n + steps) // 16 for n in lengths]


def test_split_attention_equals_fused_attention_over_the_whole_context() -> None:
    import mlx.core as mx
    from scripts import kv_layouts

    mx.random.seed(1)
    rows, heads, kv_heads, dim, prefix, tail = 3, 4, 2, 8, 50, 7
    q = mx.random.normal((rows, heads, 1, dim)).astype(mx.bfloat16)
    k_prefix, v_prefix = (
        mx.random.normal((1, kv_heads, prefix, dim)).astype(mx.bfloat16) for _ in range(2)
    )
    k_tail, v_tail = (
        mx.random.normal((rows, kv_heads, tail, dim)).astype(mx.bfloat16) for _ in range(2)
    )
    scale = dim**-0.5
    whole = mx.fast.scaled_dot_product_attention(
        q,
        mx.concatenate([mx.broadcast_to(k_prefix, (rows, kv_heads, prefix, dim)), k_tail], 2),
        mx.concatenate([mx.broadcast_to(v_prefix, (rows, kv_heads, prefix, dim)), v_tail], 2),
        scale=scale,
    )
    split = kv_layouts.split_attention(q, k_prefix, v_prefix, k_tail, v_tail, scale)
    assert split.shape == whole.shape
    assert split.dtype == whole.dtype
    assert mx.allclose(split.astype(mx.float32), whole.astype(mx.float32), atol=2e-2).item()


def test_each_round_starts_with_the_next_candidate(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]", monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first candidate of a cell runs on a GPU clock the previous cell left; rotating the
    # order spreads that over every candidate.
    from scripts import kv_layouts

    runner, tokenizer = mlx_loaded
    tokens = kv_layouts.long_prompt(tokenizer, 33)
    source = kv_layouts.prefill(runner.model, tokens)
    real_build, order = kv_layouts.build, []

    def recorded(
        kind: "kv_layouts.Candidate",
        source: "kv_layouts.LayerKVs",
        lengths: list[int],
        *,
        pool_blocks: int,
    ) -> list[object]:
        order.append(kind)
        return real_build(kind, source, lengths, pool_blocks=pool_blocks)

    monkeypatch.setattr(kv_layouts, "build", recorded)
    kv_layouts.measure(
        kv_layouts.InProcess(runner.model, tokens, source, pool_blocks=POOL),
        rows=(1,),
        contexts=(32,),
        warmup=1,
        steps=2,
        rounds=4,
    )
    n = len(kv_layouts.CANDIDATES)
    starts = [order[i * n] for i in range(4)]
    assert starts == list(kv_layouts.CANDIDATES)
    assert all(
        sorted(order[i * n : (i + 1) * n]) == sorted(kv_layouts.CANDIDATES) for i in range(4)
    )


def test_a_sample_from_a_fresh_process_matches_one_in_this_process(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]",
) -> None:
    from scripts import kv_layouts

    runner, tokenizer = mlx_loaded
    tokens = kv_layouts.long_prompt(tokenizer, 41)
    source = kv_layouts.prefill(runner.model, tokens)
    here = kv_layouts.InProcess(runner.model, tokens, source, pool_blocks=POOL)
    isolated = kv_layouts.Isolated()
    for kind in ("e7", "b"):
        want = here.decode(2, 40, kind, 1, 3)
        got = isolated.decode(2, 40, kind, 1, 3)
        assert got.tokens == want.tokens
        assert got.mean_ms > 0
        assert got.held_mib > 0
    assert isolated.membership(2, 40, "leave") > 0
