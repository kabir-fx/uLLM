"""E8 (decision 0032): a fixed pool of 16-token blocks, one block table per sequence."""

import hashlib
import struct

import pytest

from ullm.core.block_manager import BlockManager, OutOfBlocks, prefix_keys


def test_a_prompt_takes_one_block_per_16_tokens_rounded_up() -> None:
    blocks = BlockManager(num_blocks=8)
    blocks.allocate(seq=0, num_tokens=33)
    assert len(blocks.table(0)) == 3
    assert (blocks.num_free, blocks.num_in_use, blocks.num_cached) == (5, 3, 0)


def test_two_sequences_get_different_blocks() -> None:
    blocks = BlockManager(num_blocks=4)
    blocks.allocate(seq=0, num_tokens=32)
    blocks.allocate(seq=1, num_tokens=32)
    assert not set(blocks.table(0)) & set(blocks.table(1))


def test_can_allocate_counts_the_free_blocks() -> None:
    blocks = BlockManager(num_blocks=2)
    assert blocks.can_allocate(32)
    assert not blocks.can_allocate(33)


def test_allocating_past_the_pool_raises_and_changes_nothing() -> None:
    blocks = BlockManager(num_blocks=2)
    blocks.allocate(seq=0, num_tokens=16)
    with pytest.raises(OutOfBlocks):
        blocks.allocate(seq=1, num_tokens=17)
    assert blocks.num_free == 1
    with pytest.raises(KeyError):
        blocks.table(1)


def test_freeing_returns_every_block_and_they_are_reusable() -> None:
    blocks = BlockManager(num_blocks=3)
    blocks.allocate(seq=0, num_tokens=48)
    blocks.free(0)
    assert blocks.num_free == 3
    blocks.allocate(seq=1, num_tokens=48)
    assert blocks.num_in_use == 3


def test_a_sequence_is_allocated_once() -> None:
    blocks = BlockManager(num_blocks=4)
    blocks.allocate(seq=0, num_tokens=1)
    with pytest.raises(ValueError, match="already"):
        blocks.allocate(seq=0, num_tokens=1)


def test_free_names_only_the_blocks_no_other_table_still_holds() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=4)
    assert blocks.register(0, 0, key=10)
    (shared,) = blocks.table(0)
    blocks.allocate(seq=1, num_tokens=6, shared=(shared,))
    own = blocks.table(1)[1]
    assert blocks.free(1) == (own,)
    assert blocks.ref_count(shared) == 1


def test_freeing_an_unknown_sequence_raises() -> None:
    with pytest.raises(KeyError):
        BlockManager(num_blocks=1).free(0)


@pytest.mark.parametrize("num_tokens", [0, -1])
def test_a_sequence_holds_at_least_one_token(num_tokens: int) -> None:
    with pytest.raises(ValueError, match="at least one token"):
        BlockManager(num_blocks=1).allocate(seq=0, num_tokens=num_tokens)


def test_the_block_size_is_configurable() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    blocks.allocate(seq=0, num_tokens=9)
    assert len(blocks.table(0)) == 3


@pytest.mark.parametrize(("num_blocks", "block_size"), [(0, 16), (1, 0)])
def test_the_pool_and_the_block_are_not_empty(num_blocks: int, block_size: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        BlockManager(num_blocks=num_blocks, block_size=block_size)


def test_decode_fills_the_last_block_before_taking_another() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=3)
    blocks.append_slot(0)
    assert len(blocks.table(0)) == 1
    blocks.append_slot(0)
    assert len(blocks.table(0)) == 2


def test_appending_needs_a_block_only_when_the_last_is_full() -> None:
    blocks = BlockManager(num_blocks=2, block_size=4)
    blocks.allocate(seq=0, num_tokens=4)
    blocks.allocate(seq=1, num_tokens=3)
    blocks.append_slot(1)
    assert not blocks.can_append(0)
    assert not blocks.can_append(1)
    with pytest.raises(OutOfBlocks):
        blocks.append_slot(0)
    assert len(blocks.table(0)) == 1
    blocks.free(1)
    assert blocks.can_append(0)


def _cached(blocks: BlockManager, seq: int, keys: tuple[int, ...]) -> tuple[int, ...]:
    """Allocates ``seq`` with one full block per key, registers them and frees it."""
    blocks.allocate(seq, num_tokens=len(keys) * blocks.block_size)
    for index, key in enumerate(keys):
        assert blocks.register(seq, index, key)
    table = blocks.table(seq)
    blocks.free(seq)
    return table


def test_a_freed_block_with_a_key_is_cached_and_one_without_is_free() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=6)
    assert blocks.register(0, 0, key=10)
    first, second = blocks.table(0)
    assert blocks.free(0) == (second,)
    assert (blocks.num_free, blocks.num_cached, blocks.num_in_use) == (3, 1, 0)
    assert blocks.lookup(10) == first


def test_only_a_full_block_takes_a_key() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=6)
    with pytest.raises(ValueError, match="not full"):
        blocks.register(0, 1, key=11)
    blocks.append_slot(0)
    blocks.append_slot(0)
    assert blocks.register(0, 1, key=11)


def test_a_block_takes_one_key() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=4)
    blocks.register(0, 0, key=10)
    with pytest.raises(ValueError, match="already has a key"):
        blocks.register(0, 0, key=11)


def test_a_key_held_by_another_block_is_not_taken_over() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=4)
    blocks.allocate(seq=1, num_tokens=4)
    assert blocks.register(0, 0, key=10)
    assert not blocks.register(1, 0, key=10)
    assert blocks.lookup(10) == blocks.table(0)[0]
    blocks.free(1)
    assert blocks.num_cached == 0


def test_sharing_a_cached_block_revives_it() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    (block,) = _cached(blocks, seq=0, keys=(10,))
    blocks.allocate(seq=1, num_tokens=6, shared=(block,))
    assert blocks.table(1)[0] == block
    assert blocks.ref_count(block) == 1
    assert (blocks.num_free, blocks.num_cached, blocks.num_in_use) == (2, 0, 2)


def test_sharing_a_block_in_use_counts_both_owners() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=4)
    blocks.register(0, 0, key=10)
    (block,) = blocks.table(0)
    blocks.allocate(seq=1, num_tokens=4, shared=(block,))
    assert blocks.ref_count(block) == 2
    blocks.free(0)
    assert blocks.ref_count(block) == 1
    assert blocks.num_cached == 0


def test_only_a_block_with_a_key_is_shared() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=4)
    (block,) = blocks.table(0)
    with pytest.raises(ValueError, match="no key"):
        blocks.allocate(seq=1, num_tokens=4, shared=(block,))


def test_shared_blocks_are_distinct_and_cover_at_most_the_tokens() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    a, b = _cached(blocks, seq=0, keys=(10, 11))
    with pytest.raises(ValueError, match="twice"):
        blocks.allocate(seq=1, num_tokens=8, shared=(a, a))
    with pytest.raises(ValueError, match="more tokens"):
        blocks.allocate(seq=1, num_tokens=7, shared=(a, b))
    assert blocks.num_cached == 2


def test_free_blocks_are_taken_before_cached_ones() -> None:
    blocks = BlockManager(num_blocks=2, block_size=4)
    _cached(blocks, seq=0, keys=(10,))
    blocks.allocate(seq=1, num_tokens=4)
    assert blocks.lookup(10) is not None
    assert blocks.evictions == 0


def test_an_empty_pool_evicts_the_least_recently_cached_block() -> None:
    blocks = BlockManager(num_blocks=2, block_size=4)
    (old,) = _cached(blocks, seq=0, keys=(10,))
    blocks.allocate(seq=1, num_tokens=4)
    blocks.register(1, 0, key=11)
    blocks.free(1)
    assert blocks.can_allocate(8)
    blocks.allocate(seq=2, num_tokens=4)
    assert blocks.table(2) == (old,)
    assert blocks.lookup(10) is None
    assert blocks.lookup(11) is not None
    assert blocks.evictions == 1


def test_a_freed_table_is_evicted_tail_first() -> None:
    """A later block is useful only after every block before it, so it goes first."""
    blocks = BlockManager(num_blocks=3, block_size=4)
    head, _, tail = _cached(blocks, seq=0, keys=(10, 11, 12))
    blocks.allocate(seq=1, num_tokens=4)
    assert blocks.table(1) == (tail,)
    assert blocks.lookup(10) == head


def test_reviving_a_cached_block_does_not_count_it_as_room() -> None:
    blocks = BlockManager(num_blocks=2, block_size=4)
    a, b = _cached(blocks, seq=0, keys=(10, 11))
    assert blocks.can_allocate(8, shared=(a,))
    assert not blocks.can_allocate(9, shared=(a,))
    with pytest.raises(OutOfBlocks):
        blocks.allocate(seq=1, num_tokens=9, shared=(a,))
    assert blocks.num_cached == 2
    blocks.allocate(seq=1, num_tokens=8, shared=(a,))
    assert blocks.table(1) == (a, b)
    assert blocks.lookup(11) is None


def test_a_hit_moves_a_block_to_the_back_of_the_eviction_order() -> None:
    blocks = BlockManager(num_blocks=3, block_size=4)
    (a,) = _cached(blocks, seq=0, keys=(10,))
    (b,) = _cached(blocks, seq=1, keys=(11,))
    blocks.allocate(seq=2, num_tokens=4, shared=(a,))
    blocks.free(2)
    blocks.allocate(seq=3, num_tokens=8)
    assert blocks.lookup(11) is None
    assert blocks.lookup(10) == a
    assert b in blocks.table(3)


def test_a_shared_block_is_not_evicted_to_make_room_for_its_own_sequence() -> None:
    blocks = BlockManager(num_blocks=2, block_size=4)
    (oldest,) = _cached(blocks, seq=0, keys=(10,))
    (newer,) = _cached(blocks, seq=1, keys=(11,))
    blocks.allocate(seq=2, num_tokens=8, shared=(oldest,))
    assert blocks.table(2) == (oldest, newer)
    assert blocks.lookup(10) == oldest


@pytest.mark.parametrize("index", [-1, 2])
def test_register_takes_an_index_inside_the_table(index: int) -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    blocks.allocate(seq=0, num_tokens=6)
    with pytest.raises(ValueError, match="not full"):
        blocks.register(0, index, key=10)


def test_usage_counts_each_state_and_the_empty_slots_of_last_blocks() -> None:
    blocks = BlockManager(num_blocks=8)
    blocks.allocate(seq=0, num_tokens=33)  # 3 blocks, 15 slots empty
    blocks.allocate(seq=1, num_tokens=16)  # 1 full block
    blocks.register(seq=1, index=0, key=7)
    blocks.free(1)  # Cached
    usage = blocks.usage()
    assert (usage.num_blocks, usage.free, usage.in_use, usage.cached) == (8, 4, 3, 1)
    assert usage.empty_slots == 15
    assert usage.waste_ratio == 15 / 48


def test_an_idle_pool_wastes_nothing() -> None:
    usage = BlockManager(num_blocks=2).usage()
    assert (usage.free, usage.in_use, usage.empty_slots, usage.waste_ratio) == (2, 0, 0, 0.0)


# E10 (decision 0037): chained prefix keys, prompt allocation and caching after the prefill.


def test_a_key_stands_for_the_whole_prefix_not_one_block() -> None:
    a = prefix_keys([1, 2, 3, 4, 5, 6, 7, 8], block_size=4, salt=None)
    b = prefix_keys([9, 2, 3, 4, 5, 6, 7, 8], block_size=4, salt=None)
    assert len(a) == len(b) == 2
    assert a[0] != b[0]
    assert a[1] != b[1]  # same tokens, different history


def test_keys_cover_full_blocks_only_and_are_stable() -> None:
    assert prefix_keys([1, 2, 3, 4, 5, 6, 7], block_size=4, salt=None) == prefix_keys(
        [1, 2, 3, 4], 4, salt=None
    )
    assert prefix_keys([1, 2, 3], block_size=4, salt=None) == []
    assert prefix_keys([1, 2, 3, 4], 4, salt=None) == prefix_keys([1, 2, 3, 4, 99], 4, salt=None)


def _served(blocks: BlockManager, seq: int, prompt: list[int]) -> int:
    cached = blocks.allocate_prompt(seq, prompt, share=True, salt=None)
    blocks.cache_prompt(seq)
    return cached


def test_a_repeated_prompt_shares_its_full_blocks_but_never_its_last_token() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    prompt = list(range(10))  # two full blocks and two tokens
    assert _served(blocks, 0, prompt) == 0
    blocks.free(0)
    assert blocks.num_cached == 2
    assert _served(blocks, 1, prompt) == 8
    assert blocks.num_cached == 0
    assert blocks.ref_count(blocks.table(1)[0]) == 1


def test_a_prompt_of_whole_blocks_keeps_its_last_block_for_the_prefill() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    prompt = list(range(8))
    _served(blocks, 0, prompt)
    assert blocks.allocate_prompt(1, prompt, share=True, salt=None) == 4
    first, last = blocks.table(1)
    assert first == blocks.table(0)[0]
    assert last != blocks.table(0)[1]


def test_one_changed_early_token_gives_no_hit() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    _served(blocks, 0, list(range(12)))
    assert blocks.allocate_prompt(1, [99, *range(1, 12)], share=True, salt=None) == 0


def test_hits_stop_at_the_first_miss() -> None:
    blocks = BlockManager(num_blocks=12, block_size=4)
    _served(blocks, 0, list(range(13)))
    assert blocks.allocate_prompt(1, [*range(4), 99, *range(5, 13)], share=True, salt=None) == 4


def test_blocks_get_keys_only_when_cache_prompt_is_called() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    blocks.allocate_prompt(0, list(range(8)), share=True, salt=None)
    blocks.free(0)  # the prefill raised: no keys were registered
    assert (blocks.num_free, blocks.num_cached) == (8, 0)


def test_without_share_nothing_is_looked_up_or_cached() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    _served(blocks, 0, list(range(8)))
    assert blocks.allocate_prompt(1, list(range(8)), share=False, salt=None) == 0
    own = blocks.table(1)
    assert not set(own) & set(blocks.table(0))
    blocks.cache_prompt(1)
    assert blocks.free(1) == tuple(reversed(own))
    assert blocks.num_cached == 0


def test_cache_prompt_twice_changes_nothing() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    _served(blocks, 0, list(range(8)))
    blocks.cache_prompt(0)
    blocks.free(0)
    assert blocks.num_cached == 2


def test_a_block_whose_key_another_block_holds_stays_without_a_key() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    prompt = list(range(8))
    blocks.allocate_prompt(0, prompt, share=True, salt=None)
    # admitted before seq 0's prefill ended
    blocks.allocate_prompt(1, prompt, share=True, salt=None)
    blocks.cache_prompt(0)
    blocks.cache_prompt(1)
    own = blocks.table(1)
    assert blocks.free(1) == tuple(reversed(own))
    blocks.free(0)
    assert blocks.num_cached == 2


def test_decode_blocks_get_no_key() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    _served(blocks, 0, list(range(4)))
    for _ in range(4):
        blocks.append_slot(0)
    blocks.cache_prompt(0)
    blocks.free(0)
    assert blocks.num_cached == 1


def test_usage_reports_the_evictions() -> None:
    blocks = BlockManager(num_blocks=2, block_size=4)
    _served(blocks, 0, list(range(8)))
    blocks.free(0)
    _served(blocks, 1, [9] * 8)
    assert blocks.usage().evictions == blocks.evictions == 2


def test_a_prompt_fits_when_its_new_blocks_and_the_spare_fit_the_free_and_cached_blocks() -> None:
    blocks = BlockManager(num_blocks=7, block_size=4)
    _served(blocks, 0, list(range(8)))  # two blocks in use, five Free
    _served(blocks, 1, [70, 71, 72, 73])
    blocks.free(1)  # one Cached, four Free
    prompt = [*range(8), 50, 51]  # two hits in use, one new block
    assert blocks.prompt_fits(prompt, share=True, spare=4, salt=None)
    assert not blocks.prompt_fits(prompt, share=True, spare=5, salt=None)
    assert blocks.prompt_fits(prompt, share=False, spare=2, salt=None)
    assert not blocks.prompt_fits(prompt, share=False, spare=3, salt=None)
    assert (blocks.num_free, blocks.num_cached) == (4, 1)


def test_cache_held_keys_every_full_block_so_a_preempted_sequence_hits_them_again() -> None:
    """Decision 0038: the prompt blocks and the blocks its decode filled."""
    blocks = BlockManager(num_blocks=8, block_size=4)
    prompt = list(range(6))
    _served(blocks, 0, prompt)
    for _ in range(4):
        blocks.append_slot(0)  # the KV now holds the prompt and four sampled tokens
    held = [*prompt, 90, 91, 92, 93]
    blocks.cache_held(0, held)
    blocks.free(0)
    assert blocks.num_cached == 2
    assert blocks.allocate_prompt(1, [*held, 94], share=True, salt=None) == 8


def test_cache_held_needs_the_tokens_the_table_holds() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    blocks.allocate_prompt(0, list(range(6)), share=True, salt=None)
    with pytest.raises(ValueError, match="holds 6 tokens"):
        blocks.cache_held(0, list(range(5)))


# E12 (decision 0039): the cache salt seeds the chain's root, and the table keeps it.


def _chain(root: bytes, tokens: list[int], block_size: int) -> list[int]:
    """0037's formula, written out: the reference the keys are held to."""
    keys, prev = [], root
    for end in range(block_size, len(tokens) + 1, block_size):
        h = hashlib.blake2b(prev, digest_size=16)
        h.update(struct.pack(f"<{block_size}I", *tokens[end - block_size : end]))
        prev = h.digest()
        keys.append(int.from_bytes(prev, "little"))
    return keys


def test_no_salt_keeps_the_zero_root() -> None:
    tokens = list(range(9))
    assert prefix_keys(tokens, 4, salt=None) == _chain(bytes(16), tokens, 4)


def test_a_salt_roots_the_chain_in_its_personalised_digest() -> None:
    tokens = list(range(9))
    root = hashlib.blake2b(b"tenant-a", digest_size=16, person=b"ullm-cache-salt").digest()
    assert prefix_keys(tokens, 4, salt="tenant-a") == _chain(root, tokens, 4)


def test_each_salt_changes_every_key() -> None:
    tokens = list(range(12))
    a, b, none = (prefix_keys(tokens, 4, salt=s) for s in ("a", "b", None))
    assert prefix_keys(tokens, 4, salt="a") == a
    for i in range(3):
        assert len({a[i], b[i], none[i]}) == 3


def _served_salted(blocks: BlockManager, seq: int, prompt: list[int], salt: str | None) -> int:
    cached = blocks.allocate_prompt(seq, prompt, share=True, salt=salt)
    blocks.cache_prompt(seq)
    return cached


@pytest.mark.parametrize(
    ("first", "second", "hits"),
    [
        ("a", "a", 8),
        ("a", "b", 0),
        ("a", None, 0),
        (None, "a", 0),
        (None, None, 8),
    ],
)
def test_a_prompt_hits_only_blocks_cached_under_its_own_salt(
    first: str | None, second: str | None, hits: int
) -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    prompt = list(range(10))
    _served_salted(blocks, 0, prompt, first)
    assert blocks.allocate_prompt(1, prompt, share=True, salt=second) == hits


def test_prompt_fits_counts_hits_only_under_its_own_salt() -> None:
    blocks = BlockManager(num_blocks=4, block_size=4)
    _served_salted(blocks, 0, list(range(8)), "a")  # two in use, two Free
    prompt = [*range(8), 50, 51]
    assert blocks.prompt_fits(prompt, share=True, spare=1, salt="a")  # one new block
    assert not blocks.prompt_fits(prompt, share=True, spare=1, salt="b")  # three new


def test_cache_held_keys_decode_blocks_under_the_tables_salt() -> None:
    blocks = BlockManager(num_blocks=8, block_size=4)
    prompt = list(range(6))
    _served_salted(blocks, 0, prompt, "a")
    for _ in range(4):
        blocks.append_slot(0)
    held = [*prompt, 90, 91, 92, 93]
    blocks.cache_held(0, held)
    blocks.free(0)
    probe = [*held, 94]
    assert blocks.allocate_prompt(1, probe, share=True, salt="b") == 0
    blocks.free(1)
    assert blocks.allocate_prompt(2, probe, share=True, salt=None) == 0
    blocks.free(2)
    assert blocks.allocate_prompt(3, probe, share=True, salt="a") == 8
