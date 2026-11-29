"""Logical KV blocks (E8, decision 0032). MLX-free, engine thread only.

The manager owns every block table. A block is Free (no contents), In use
(ref count >= 1, never evicted) or Cached (ref count 0, contents and key kept
for a later prefix hit, evicted least recently cached first). Keys are E10's
chained prefix hashes (decision 0037).
"""

import hashlib
import struct
from collections import OrderedDict, deque
from collections.abc import Sequence
from dataclasses import dataclass, field

from ullm.runner.base import BlockId, SeqId
from ullm.telemetry import events as ev

BlockKey = int


def prefix_keys(tokens: Sequence[int], block_size: int, *, salt: str | None) -> list[BlockKey]:
    """One key per full block, each over the key before it: a key names the whole prefix.

    A cryptographic digest, because prompts come from clients and a collision would let
    one request read another's KV (decision 0037). The salt roots the chain, so no key of
    one salt equals a key of another (decision 0039).
    """
    keys = []
    prev = bytes(16) if salt is None else _salt_root(salt)
    for end in range(block_size, len(tokens) + 1, block_size):
        h = hashlib.blake2b(prev, digest_size=16)
        h.update(struct.pack(f"<{block_size}I", *tokens[end - block_size : end]))
        prev = h.digest()
        keys.append(int.from_bytes(prev, "little"))
    return keys


def _salt_root(salt: str) -> bytes:
    return hashlib.blake2b(salt.encode(), digest_size=16, person=b"ullm-cache-salt").digest()


class OutOfBlocks(Exception):
    """The pool cannot give the blocks asked for. Nothing was changed."""


@dataclass(frozen=True, slots=True)
class KvUsage:
    """The pool at one moment, for E8's metrics (decision 0035)."""

    num_blocks: int
    block_size: int
    free: int
    in_use: int
    cached: int
    empty_slots: int  # unwritten slots in each table's last block: the only waste
    evictions: int = 0  # Cached blocks taken for new contents, since the pool was built

    @classmethod
    def idle(cls, num_blocks: int, block_size: int) -> "KvUsage":
        return cls(num_blocks, block_size, free=num_blocks, in_use=0, cached=0, empty_slots=0)

    @property
    def waste_ratio(self) -> float:
        """Empty slots over the slots of the blocks in use; 0 with none in use."""
        slots = self.in_use * self.block_size
        return self.empty_slots / slots if slots else 0.0


@dataclass(slots=True)
class _Table:
    blocks: list[BlockId]
    num_tokens: int
    prompt_keys: list[BlockKey] = field(default_factory=list)  # registered by cache_prompt
    salt: str | None = None  # every key of this table is in this salt's namespace (0039)


class BlockManager:
    def __init__(self, num_blocks: int, block_size: int = 16) -> None:
        if num_blocks < 1 or block_size < 1:
            raise ValueError("num_blocks and block_size must be at least 1")
        self.num_blocks = num_blocks
        self.block_size = block_size
        self.evictions = 0
        self._refs = [0] * num_blocks
        self._free: deque[BlockId] = deque(range(num_blocks))
        self._cached: OrderedDict[BlockId, None] = OrderedDict()  # oldest first
        self._key_of: dict[BlockId, BlockKey] = {}
        self._block_of: dict[BlockKey, BlockId] = {}
        self._tables: dict[SeqId, _Table] = {}

    @property
    def num_free(self) -> int:
        return len(self._free)

    @property
    def num_in_use(self) -> int:
        return self.num_blocks - len(self._free) - len(self._cached)

    @property
    def num_cached(self) -> int:
        return len(self._cached)

    def usage(self) -> KvUsage:
        return KvUsage(
            num_blocks=self.num_blocks,
            block_size=self.block_size,
            free=self.num_free,
            in_use=self.num_in_use,
            cached=self.num_cached,
            empty_slots=sum(
                len(t.blocks) * self.block_size - t.num_tokens for t in self._tables.values()
            ),
            evictions=self.evictions,
        )

    def states(self) -> tuple[tuple[SeqId, ...], bytes]:
        """One C2 ``kv.snapshot`` byte per block, and the sequences its owned bytes name."""
        states = bytearray(self.num_blocks)
        for block in self._cached:
            states[block] = ev.BLOCK_CACHED
        owners: list[SeqId] = []
        for seq, table in self._tables.items():
            owned = ev.BLOCK_OWNED_BASE + len(owners)
            for block in table.blocks:
                states[block] = ev.BLOCK_SHARED if self._refs[block] > 1 else owned
            if any(self._refs[block] == 1 for block in table.blocks):
                owners.append(seq)
        return tuple(owners), bytes(states)

    def ref_count(self, block: BlockId) -> int:
        return self._refs[block]

    def table(self, seq: SeqId) -> tuple[BlockId, ...]:
        return tuple(self._tables[seq].blocks)

    def lookup(self, key: BlockKey) -> BlockId | None:
        return self._block_of.get(key)

    def can_allocate(self, num_tokens: int, shared: Sequence[BlockId] = ()) -> bool:
        """A shared block that is Cached leaves the cache, so it is not room for new blocks."""
        self._check_allocation(num_tokens, shared)
        revived = sum(self._refs[b] == 0 for b in shared)
        new = self._blocks_for(num_tokens) - len(shared)
        return new <= len(self._free) + len(self._cached) - revived

    def allocate(self, seq: SeqId, num_tokens: int, shared: Sequence[BlockId] = ()) -> None:
        """A table for ``num_tokens``: the ``shared`` prefix blocks first, then new blocks."""
        if seq in self._tables:
            raise ValueError(f"seq {seq} is already allocated")
        if not self.can_allocate(num_tokens, shared):
            raise OutOfBlocks(f"seq {seq} needs {self._blocks_for(num_tokens)} blocks")
        # Revive the shared blocks before taking new ones, so none of them is evicted.
        for block in shared:
            self._cached.pop(block, None)
            self._refs[block] += 1
        new = [self._take() for _ in range(self._blocks_for(num_tokens) - len(shared))]
        self._tables[seq] = _Table([*shared, *new], num_tokens)

    def allocate_prompt(
        self, seq: SeqId, prompt: Sequence[int], share: bool, *, salt: str | None
    ) -> int:
        """A table for ``prompt`` whose leading blocks are prefix hits; returns the cached tokens.

        Hits stop before the last prompt token, so the prefill computes the next-token
        logits in a block of the sequence's own (decision 0037). Without ``share``,
        nothing is looked up and ``cache_prompt`` registers nothing.
        """
        keys = prefix_keys(prompt, self.block_size, salt=salt) if share else []
        hits = self._hits(keys, len(prompt))
        self.allocate(seq, len(prompt), hits)
        self._tables[seq].prompt_keys = keys
        self._tables[seq].salt = salt
        return len(hits) * self.block_size

    def prompt_fits(
        self, prompt: Sequence[int], share: bool, spare: int, *, salt: str | None
    ) -> bool:
        """Whether ``allocate_prompt`` would succeed and still leave ``spare`` blocks to take."""
        keys = prefix_keys(prompt, self.block_size, salt=salt) if share else []
        hits = self._hits(keys, len(prompt))
        revived = sum(self._refs[b] == 0 for b in hits)
        new = self._blocks_for(len(prompt)) - len(hits)
        return new + spare <= len(self._free) + len(self._cached) - revived

    def _hits(self, keys: Sequence[BlockKey], num_tokens: int) -> list[BlockId]:
        hits = []
        for key in keys[: (num_tokens - 1) // self.block_size]:
            block = self._block_of.get(key)
            if block is None:
                break
            hits.append(block)
        return hits

    def cache_prompt(self, seq: SeqId) -> None:
        """Gives the full prompt blocks their keys: call it only once their KV is written."""
        self._register_new(seq, self._tables[seq].prompt_keys)

    def cache_held(self, seq: SeqId, tokens: Sequence[int]) -> None:
        """Gives keys to every full block of ``tokens``, the tokens the sequence's KV holds,
        decode blocks included: a preempted sequence then hits them again (decision 0038).
        They take the salt the table was allocated with (decision 0039)."""
        table = self._tables[seq]
        if len(tokens) != table.num_tokens:
            raise ValueError(f"seq {seq} holds {table.num_tokens} tokens, not {len(tokens)}")
        self._register_new(seq, prefix_keys(tokens, self.block_size, salt=table.salt))

    def _register_new(self, seq: SeqId, keys: Sequence[BlockKey]) -> None:
        """``keys[i]`` for the table's block ``i``, unless that block has a key already."""
        table = self._tables[seq]
        for index, key in enumerate(keys):
            if table.blocks[index] not in self._key_of:
                self.register(seq, index, key)

    def can_append(self, seq: SeqId) -> bool:
        has_slot = self._tables[seq].num_tokens % self.block_size != 0
        return has_slot or bool(self._free) or bool(self._cached)

    def can_append_all(self, seqs: Sequence[SeqId]) -> bool:
        """Whether one more token for each of ``seqs`` fits: a full last block takes a block."""
        full = sum(self._tables[seq].num_tokens % self.block_size == 0 for seq in seqs)
        return full <= len(self._free) + len(self._cached)

    def append_slot(self, seq: SeqId) -> None:
        """Room for one more token: decode writes into the last block, or a new one when full."""
        table = self._tables[seq]
        if not self.can_append(seq):
            raise OutOfBlocks(f"seq {seq} needs a block")
        if table.num_tokens % self.block_size == 0:
            table.blocks.append(self._take())
        table.num_tokens += 1

    def register(self, seq: SeqId, index: int, key: BlockKey) -> bool:
        """Gives the full block at ``index`` of the table its prefix key.

        False when another block already holds ``key``: this block stays without
        a key and becomes Free when released.
        """
        table = self._tables[seq]
        if index < 0 or (index + 1) * self.block_size > table.num_tokens:
            raise ValueError(f"block {index} of seq {seq} is not full")
        block = table.blocks[index]
        if block in self._key_of:
            raise ValueError(f"block {block} already has a key")
        if key in self._block_of:
            return False
        self._key_of[block] = key
        self._block_of[key] = block
        return True

    def free(self, seq: SeqId) -> tuple[BlockId, ...]:
        """The blocks that became Free: their contents are no longer needed (decision 0034)."""
        freed = []
        # Tail first: a later block is useful only after every block before it,
        # so it should be evicted first.
        for block in reversed(self._tables.pop(seq).blocks):
            self._refs[block] -= 1
            if self._refs[block] > 0:
                continue
            if block in self._key_of:
                self._cached[block] = None
            else:
                self._free.append(block)
                freed.append(block)
        return tuple(freed)

    def _check_allocation(self, num_tokens: int, shared: Sequence[BlockId]) -> None:
        if num_tokens < 1:
            raise ValueError("a sequence holds at least one token")
        if len(set(shared)) != len(shared):
            raise ValueError("a block is shared twice")
        if len(shared) * self.block_size > num_tokens:
            raise ValueError("the shared blocks hold more tokens than the sequence")
        if any(b not in self._key_of for b in shared):
            raise ValueError("a shared block has no key, so it is not full")

    def _blocks_for(self, num_tokens: int) -> int:
        return -(-num_tokens // self.block_size)

    def _take(self) -> BlockId:
        if self._free:
            block = self._free.popleft()
        else:
            block, _ = self._cached.popitem(last=False)
            del self._block_of[self._key_of.pop(block)]
            self.evictions += 1
        self._refs[block] = 1
        return block
