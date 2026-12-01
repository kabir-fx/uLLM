"""The sampler (E2, decision 0009): one token per row of ``[B, vocab]`` logits.

Each row carries its own settings. A sampled row draws with a key derived from
its sequence's seed and the position the token takes, so a seed reproduces a
reply whatever shares the batch. A seeded sequence rebuilt after preemption draws
with the same keys, but its tokens match only while its logits do: a prefill
computes bf16 logits that differ from decode's (decision 0008). Without a seed,
the runner draws a new one when the sequence is added again (decision 0038).
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

import mlx.core as mx

from ullm.runner.base import Mask, SamplingParams


@dataclass(frozen=True, slots=True)
class SampleRow:
    params: SamplingParams
    seed: int  # the request's seed, or one the runner drew for it
    position: int  # the index the sampled token takes in its sequence
    allowed: mx.array | None = None  # [vocab] bool from ``unpack``; None allows every token


def unpack(mask: Mask, vocab_size: int) -> mx.array:
    """A C3 mask as ``[vocab_size]`` bool: bit i % 8 of byte i // 8 is token i."""
    # mx.array reads any buffer; its stub lists only DLPack objects, as of MLX 0.32.4.
    packed = mx.array(cast(Any, memoryview(mask)))[:, None]
    return ((packed >> mx.arange(8, dtype=mx.uint8)) & 1).reshape(-1)[:vocab_size] == 1


def sample(logits: mx.array, rows: Sequence[SampleRow]) -> mx.array:
    """``[B]`` token ids, lazy: the caller evaluates them (rule 4)."""
    if logits.shape[0] != len(rows):
        raise ValueError(f"one sampling row per logits row: {logits.shape[0]} and {len(rows)}")
    return mx.stack([_one(logits[i], row) for i, row in enumerate(rows)])


def _one(logits: mx.array, row: SampleRow) -> mx.array:
    params = row.params
    if row.allowed is not None:
        # Before everything else, so greedy, top-p and top-k see only allowed tokens (0049).
        logits = mx.where(row.allowed, logits, -mx.inf)
    if params.temperature == 0:
        # The argmax of log-probabilities in the model's dtype, as mlx-lm's greedy sampler
        # takes it: in bf16 the subtraction can tie two close logits (decision 0008).
        return mx.argmax(logits - mx.logsumexp(logits, keepdims=True))
    logprobs = logits.astype(mx.float32)
    logprobs = logprobs - mx.logsumexp(logprobs, keepdims=True)
    # The masks see the untempered distribution, as in mlx-lm (decision 0009).
    keep = mx.ones(logprobs.shape, dtype=mx.bool_)
    if params.top_p < 1:
        keep = keep & _top_p(logprobs, params.top_p)
    if 0 < params.top_k < logprobs.shape[-1]:
        keep = keep & _top_k(logprobs, params.top_k)
    # With the max at 0, a tiny temperature leaves the most likely token at 0 instead of
    # scaling every token past float32 to -inf.
    tempered = (logprobs - logprobs.max()) / params.temperature
    return mx.random.categorical(mx.where(keep, tempered, -mx.inf), key=_key(row))


def _top_p(logprobs: mx.array, top_p: float) -> mx.array:
    """The most likely tokens until their mass reaches ``top_p``, at least one. Ties at the
    edge stay."""
    ordered = -mx.sort(-logprobs)
    probs = mx.exp(ordered)
    kept = mx.maximum(((mx.cumsum(probs) - probs) < top_p).sum(), 1)  # top_p may round to 0
    return logprobs >= ordered[kept - 1]


def _top_k(logprobs: mx.array, top_k: int) -> mx.array:
    """The ``top_k`` most likely tokens. Ties with the last one stay."""
    return logprobs >= mx.topk(logprobs, top_k).min()


def _key(row: SampleRow) -> mx.array:
    # mx.random.key takes a uint64; a hash maps any int seed into that range.
    digest = hashlib.blake2b(f"{row.seed}:{row.position}".encode(), digest_size=8).digest()
    return mx.random.key(int.from_bytes(digest))
