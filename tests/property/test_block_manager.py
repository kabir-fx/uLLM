"""Q2 for E8 (decision 0032): random allocate, share, append, register, preempt, free and
evict sequences, with every invariant checked after each operation. E10's prompts
(decision 0037) draw tokens from two values, so their prefixes repeat often.

The model knows each sequence's token count, which key each of its blocks was given,
and the order in which blocks became Cached, so it can tell when the manager hands
out, finds, forgets or evicts the wrong block. Eviction has no rule of its own: it
happens whenever the free list runs out. Argument checks are the unit tests' job.
"""

from collections import Counter

from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from ullm.core.block_manager import BlockManager, OutOfBlocks, prefix_keys
from ullm.telemetry import events as ev

NUM_BLOCKS = 6
BLOCK_SIZE = 4
KEYS = range(10)  # few, so keys collide and blocks are shared often

PICK = st.integers(0, 1 << 16)
PROMPTS = st.lists(st.integers(0, 1), min_size=1, max_size=3 * BLOCK_SIZE + 1)


def _blocks_for(num_tokens: int) -> int:
    return -(-num_tokens // BLOCK_SIZE)


class BlockMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.blocks = BlockManager(NUM_BLOCKS, BLOCK_SIZE)
        self.tokens: dict[int, int] = {}  # live seq -> its token count, in allocation order
        self.keys: dict[tuple[int, int], int] = {}  # (live seq, block index) -> its key
        self.cached: list[int] = []  # the model's Cached blocks, least recently cached first
        self.evictions = 0
        self.next_seq = 0
        self.seen: list[int] = list(KEYS)  # every key a lookup could find
        self.pending: dict[int, list[int]] = {}  # live seq -> the prompt keys cache_prompt gives

    def _keyed(self) -> dict[int, int]:
        """Block -> key, for every block that holds one."""
        return {b: k for k in self.seen if (b := self.blocks.lookup(k)) is not None}

    @property
    def room(self) -> int:
        return self.blocks.num_free + self.blocks.num_cached

    def _evict(self, num_new: int) -> None:
        """New blocks come from the free list first, then from the oldest Cached blocks."""
        evicted = max(0, num_new - self.blocks.num_free)
        del self.cached[:evicted]
        self.evictions += evicted

    def _pick(self, pick: int) -> int:
        return list(self.tokens)[pick % len(self.tokens)]

    def _allocate(
        self,
        num_tokens: int,
        shared: tuple[int, ...],
        keys: tuple[int, ...],
        prompt: list[int] | None = None,
    ) -> int | None:
        seq, self.next_seq = self.next_seq, self.next_seq + 1
        revived = sum(self.blocks.ref_count(b) == 0 for b in shared)
        fits = _blocks_for(num_tokens) - len(shared) <= self.room - revived
        assert self.blocks.can_allocate(num_tokens, shared) == fits
        if not fits:
            before = (self.blocks.num_free, self.blocks.num_cached, self.blocks.evictions)
            try:
                self._call_allocate(seq, num_tokens, shared, prompt)
            except OutOfBlocks:
                after = (self.blocks.num_free, self.blocks.num_cached, self.blocks.evictions)
                assert after == before
                return None
            raise AssertionError("allocate past the pool did not raise")
        self.cached = [b for b in self.cached if b not in shared]
        self._evict(_blocks_for(num_tokens) - len(shared))
        self._call_allocate(seq, num_tokens, shared, prompt)
        assert self.blocks.table(seq)[: len(shared)] == shared
        self.tokens[seq] = num_tokens
        for index, key in enumerate(keys):
            self.keys[seq, index] = key
        return seq

    def _call_allocate(
        self, seq: int, num_tokens: int, shared: tuple[int, ...], prompt: list[int] | None
    ) -> None:
        if prompt is None:
            self.blocks.allocate(seq, num_tokens, shared)
        else:
            assert (
                self.blocks.allocate_prompt(seq, prompt, share=True, salt=None)
                == len(shared) * BLOCK_SIZE
            )

    def _release(self, seq: int) -> None:
        keyed = self._keyed()
        others = {b for s in self.tokens if s != seq for b in self.blocks.table(s)}
        freed = []
        for block in reversed(self.blocks.table(seq)):
            if block in others:
                continue
            if block in keyed:
                self.cached.append(block)
            else:
                freed.append(block)
        assert self.blocks.free(seq) == tuple(freed)
        del self.tokens[seq]
        self.pending.pop(seq, None)
        self.keys = {k: v for k, v in self.keys.items() if k[0] != seq}

    @rule(num_tokens=st.integers(1, NUM_BLOCKS * BLOCK_SIZE + 1))
    def allocate(self, num_tokens: int) -> None:
        self._allocate(num_tokens, (), ())

    @rule(picks=st.lists(PICK, min_size=1, max_size=4), extra=st.integers(0, 2 * BLOCK_SIZE))
    def share(self, picks: list[int], extra: int) -> None:
        """A prefix hit: blocks found by keys that resolve now, then new blocks."""
        found = {k: b for k in KEYS if (b := self.blocks.lookup(k)) is not None}
        if not found:
            return
        keys = list(dict.fromkeys(list(found)[p % len(found)] for p in picks))
        hits = tuple(found[k] for k in keys)
        self._allocate(len(hits) * BLOCK_SIZE + extra, hits, tuple(keys))

    @rule(prompt=PROMPTS, prefilled=st.booleans())
    def admit_a_prompt(self, prompt: list[int], prefilled: bool) -> None:
        """Hits are the leading keys that resolve, stopping before the last prompt token."""
        keys = prefix_keys(prompt, BLOCK_SIZE, salt=None)
        self.seen.extend(k for k in keys if k not in self.seen)
        hits: list[int] = []
        for key in keys[: (len(prompt) - 1) // BLOCK_SIZE]:
            if (block := self.blocks.lookup(key)) is None:
                break
            hits.append(block)
        seq = self._allocate(len(prompt), tuple(hits), tuple(keys[: len(hits)]), prompt)
        if seq is None:
            return
        self.pending[seq] = keys
        if prefilled:
            self._cache_prompt(seq)

    def _cache_prompt(self, seq: int) -> None:
        for index, key in enumerate(self.pending[seq]):
            if (seq, index) not in self.keys and self.blocks.lookup(key) is None:
                self.keys[seq, index] = key
        self.blocks.cache_prompt(seq)

    @precondition(lambda self: self.pending)
    @rule(pick=PICK)
    def prefill_returns(self, pick: int) -> None:
        """A prefill that ends after other prompts were admitted or cached."""
        seqs = list(self.pending)
        self._cache_prompt(seqs[pick % len(seqs)])

    @precondition(lambda self: self.tokens)
    @rule(pick=PICK)
    def append(self, pick: int) -> None:
        seq = self._pick(pick)
        fits = self.tokens[seq] % BLOCK_SIZE != 0 or self.room > 0
        assert self.blocks.can_append(seq) == fits
        if not fits:
            try:
                self.blocks.append_slot(seq)
            except OutOfBlocks:
                return
            raise AssertionError("append past the pool did not raise")
        if self.tokens[seq] % BLOCK_SIZE == 0:
            self._evict(1)
        self.blocks.append_slot(seq)
        self.tokens[seq] += 1

    @precondition(lambda self: self.tokens)
    @rule(pick=PICK, index=PICK, key=st.sampled_from(KEYS))
    def register(self, pick: int, index: int, key: int) -> None:
        seq = self._pick(pick)
        full = self.tokens[seq] // BLOCK_SIZE
        if full == 0:
            return
        index %= full
        if (seq, index) in self.keys:
            return  # registered here, or shared from a block with a key
        owner = self.blocks.lookup(key)
        took = self.blocks.register(seq, index, key)
        assert took == (owner is None)
        if took:
            self.keys[seq, index] = key

    @precondition(lambda self: self.tokens)
    @rule(pick=PICK)
    def free(self, pick: int) -> None:
        self._release(self._pick(pick))

    @precondition(lambda self: self.tokens)
    @rule()
    def preempt_the_newest(self) -> None:
        self._release(max(self.tokens))

    @precondition(lambda self: self.cached)
    @rule(extra=st.integers(1, 2 * BLOCK_SIZE))
    def share_the_oldest_cached_block(self, extra: int) -> None:
        """The hit most at risk: the next block taken may evict it unless it is revived first."""
        oldest = self.cached[0]
        key = self._keyed()[oldest]
        self._allocate(BLOCK_SIZE + extra, (oldest,), (key,))

    @rule()
    def drain_the_free_list(self) -> None:
        """Leaves only Cached blocks as room, so the next block taken is an eviction."""
        if self.blocks.num_free:
            self._allocate(self.blocks.num_free * BLOCK_SIZE, (), ())
            assert self.blocks.num_free == 0

    @rule()
    def fill_the_pool(self) -> None:
        """Freed blocks are reusable: everything not in use can be allocated at once."""
        if self.room == 0:
            assert not self.blocks.can_allocate(1)
            return
        self._allocate(self.room * BLOCK_SIZE, (), ())
        assert self.blocks.num_free == self.blocks.num_cached == 0

    @invariant()
    def each_block_is_owned_once_per_table_and_counted_once_per_owner(self) -> None:
        owners: Counter[int] = Counter()
        for seq, num_tokens in self.tokens.items():
            table = self.blocks.table(seq)
            assert len(table) == _blocks_for(num_tokens)
            assert len(set(table)) == len(table)
            owners.update(table)
        for block in range(NUM_BLOCKS):
            assert self.blocks.ref_count(block) == owners[block] >= 0

    @invariant()
    def free_used_and_cached_add_up_to_the_pool(self) -> None:
        used = len({b for seq in self.tokens for b in self.blocks.table(seq)})
        referenced = sum(self.blocks.ref_count(b) > 0 for b in range(NUM_BLOCKS))
        assert self.blocks.num_in_use == used == referenced
        assert self.blocks.num_free + self.blocks.num_in_use + self.blocks.num_cached == NUM_BLOCKS

    @invariant()
    def usage_counts_the_empty_slots_of_every_last_block(self) -> None:
        usage = self.blocks.usage()
        assert (usage.free, usage.in_use, usage.cached) == (
            self.blocks.num_free,
            self.blocks.num_in_use,
            self.blocks.num_cached,
        )
        empty = sum(_blocks_for(n) * BLOCK_SIZE - n for n in self.tokens.values())
        assert usage.empty_slots == empty

    @invariant()
    def a_block_in_use_keeps_its_key(self) -> None:
        for (seq, index), key in self.keys.items():
            assert self.blocks.lookup(key) == self.blocks.table(seq)[index]

    @invariant()
    def a_key_finds_its_own_contents_or_a_cached_block(self) -> None:
        cached = 0
        for key in self.seen:
            block = self.blocks.lookup(key)
            if block is None:
                continue
            if self.blocks.ref_count(block) == 0:
                cached += 1
            else:
                holders = {k for (s, i), k in self.keys.items() if self.blocks.table(s)[i] == block}
                assert holders == {key}
        assert self.blocks.num_cached == cached

    @invariant()
    def eviction_takes_the_least_recently_cached_block(self) -> None:
        cached = set(self._keyed())
        assert {b for b in cached if self.blocks.ref_count(b) == 0} == set(self.cached)
        assert self.blocks.evictions == self.evictions

    @invariant()
    def states_name_each_blocks_state_and_its_one_owner(self) -> None:
        owners, states = self.blocks.states()
        holders: dict[int, list[int]] = {}
        for seq in self.tokens:
            for block in self.blocks.table(seq):
                holders.setdefault(block, []).append(seq)
        expected = bytearray(NUM_BLOCKS)
        for block in self.cached:
            expected[block] = ev.BLOCK_CACHED
        for block, seqs in holders.items():
            if len(seqs) > 1:
                expected[block] = ev.BLOCK_SHARED
            else:
                expected[block] = ev.BLOCK_OWNED_BASE + owners.index(seqs[0])
        assert states == bytes(expected)
        sole = {seqs[0] for seqs in holders.values() if len(seqs) == 1}
        assert len(owners) == len(set(owners))
        assert set(owners) == sole


TestBlockManager = BlockMachine.TestCase
