"""C3: the runner protocol, v5 (decisions 0003, 0008, 0034, 0037, 0038 and 0049).

The boundary between the core, which makes every decision, and the runner,
which owns every tensor. The core says which sequences run and which tokens
they process; the runner runs exactly that, samples, calls ``mx.eval`` and
reports timings taken after it.

Invariants every runner keeps, and every caller may rely on:

1. Lifecycle per ``SeqId``: ``add`` once, then ``execute`` any number of times,
   then ``release`` once. ``add`` of a live id, or ``execute`` or ``release`` of
   an unknown id, raises ``ValueError``. A released id may be added again, and
   starts empty: that is how the core rebuilds a preempted sequence.
2. Positions are contiguous. A ``PrefillPlan`` starts at the number of tokens
   the runner holds for the sequence; a ``DecodePlan`` row appends one token.
   One exception, a prefix hit: when ``prefix_caching`` is true, a sequence's
   first prefill after ``add`` may start at a multiple of ``block_size``. Its
   first ``start`` tokens are then in its table's first ``start // block_size``
   blocks, which another sequence, or this id before its release, filled.
   No sequence grows past ``max_model_len``, and every token ID is in
   ``[0, vocab_size)``. A violation raises ``ValueError`` before any forward
   pass and changes nothing. Plans, ``SamplingParams``, ``add`` and ``release``
   refuse sequence ids, positions, token ids, flags, sampling settings and
   containers of the wrong type or range.
   A sequence is *prefilling* from ``add`` to its first decode, then *decoding*
   until ``release`` (decision 0019). A ``PrefillPlan`` is legal only while its
   sequence is prefilling. A ``DecodePlan`` names every decoding sequence that
   has not failed, in any order, and may name prefilling ones, which then
   decode too. Each plan carries the block table of each sequence it names, as
   it stands after the step: ``ceil(tokens / block_size)`` ids, from the core's
   block manager. ``release`` names the blocks that became Free.
3. ``StepResult.tokens`` has one entry per sampled row, in plan order.
4. An ``execute`` that fails after validation, in the forward pass or the
   eval, marks every sequence in the plan as failed. The only legal call for a
   failed sequence is ``release``.
5. Not thread-safe: only the engine thread calls a runner (rule 2).
6. A sampled row with a mask returns a token the mask allows. A mask of the wrong
   length, or one that allows no id below ``vocab_size``, raises ``ValueError``
   before any forward pass, as invariant 2's violations do. A row without a mask
   samples exactly as it would in a plan with no masks.

This module is MLX-free so ``ullm.core`` can import it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NotRequired, Protocol, TypedDict, runtime_checkable


def require_ints(name: str, values: tuple[object, ...]) -> None:
    # Annotations are not checked at runtime, and bool is a subclass of int.
    wrong = [v for v in values if type(v) is not int]
    if wrong:
        raise ValueError(f"{name} must be int, got {wrong!r}")


def _require_tuple(name: str, value: object) -> None:
    # A list stays mutable inside a frozen plan; a generator is used up by the check.
    if type(value) is not tuple:
        raise ValueError(f"{name} must be a tuple, got {type(value).__name__}")


SeqId = int  # engine-internal; the core maps request ids to these
BlockId = int  # the core's block manager hands these out; the runner maps them to KV
Mask = bytes  # bit i % 8 of byte i // 8 allows token i; llguidance's layout (0049)


def mask_bytes(vocab_size: int) -> int:
    """A mask's length: one bit per token, in whole 32-bit words."""
    return 4 * -(-vocab_size // 32)


def mask_allows(mask: Mask, token: int) -> bool:
    return bool(mask[token >> 3] >> (token & 7) & 1)


def _require_mask(mask: object) -> None:
    if mask is not None and type(mask) is not bytes:
        raise ValueError(f"a mask must be bytes or None, got {type(mask).__name__}")


class ConstraintFailed(Exception):
    """The grammar cannot go on: the request ends with an error (0049)."""


@runtime_checkable
class Constraint(Protocol):
    """One request's grammar state. The engine thread owns it from submit on (rule 2)."""

    def allowed(self) -> Mask:
        """The tokens the grammar allows next. Raises ``ConstraintFailed``."""
        ...

    def accept(self, token: int) -> None:
        """Advance past a sampled token. Raises ``ConstraintFailed``."""
        ...


@dataclass(frozen=True, slots=True)
class SamplingParams:
    temperature: float  # 0 means greedy
    top_p: float  # 1 means off
    top_k: int  # 0 means off
    seed: int | None  # None promises no reproducibility; each runner chooses its own

    def __post_init__(self) -> None:
        # The sampler divides float32 log-probabilities by the temperature, so it must be a
        # number float32 holds exactly enough: 0 (greedy) or a normal float32 (decision 0009).
        if not (
            _is_number(self.temperature)
            and (self.temperature == 0 or _FLOAT32_TINY <= self.temperature <= _FLOAT32_MAX)
        ):
            raise ValueError(
                f"temperature must be 0 or a normal float32 > 0, got {self.temperature!r}"
            )
        if not (_is_number(self.top_p) and 0 < self.top_p <= 1):
            raise ValueError(f"top_p must be in (0, 1], got {self.top_p!r}")
        if type(self.top_k) is not int or self.top_k < 0:
            raise ValueError(f"top_k must be an int >= 0, got {self.top_k!r}")
        if self.seed is not None and type(self.seed) is not int:
            raise ValueError(f"seed must be an int or None, got {self.seed!r}")
        # An int would reach MLX as an int, which it cannot convert past int64.
        object.__setattr__(self, "temperature", float(self.temperature))
        object.__setattr__(self, "top_p", float(self.top_p))


_FLOAT32_TINY = 1.1754943508222875e-38  # the smallest normal float32
_FLOAT32_MAX = 3.4028234663852886e38


def _is_number(value: object) -> bool:
    return type(value) in (int, float)


@dataclass(frozen=True, slots=True)
class RunnerInfo:
    model_id: str
    vocab_size: int
    eos_token_ids: frozenset[int]
    max_model_len: int
    block_size: int = 16  # tokens per KV block; the core sizes its block tables by it
    kv_bytes_per_token: int | None = None  # None: no real KV, so no pool from bytes (0035)
    prefix_caching: bool = True  # a first prefill may start after shared blocks (0037)

    def capped(self, max_model_len: int | None) -> "RunnerInfo":
        """This info with a shorter context, so a smaller KV pool is legal (decision 0054).
        None keeps the model's."""
        if max_model_len is None:
            return self
        if not 0 < max_model_len <= self.max_model_len:
            raise ValueError(
                f"max_model_len {max_model_len} is not in 1 to the model's {self.max_model_len}"
            )
        return replace(self, max_model_len=max_model_len)


@dataclass(frozen=True, slots=True)
class PrefillPlan:
    """Prefill one sequence, no padding (DEC-7). The runner may split the forward (0008)."""

    seq: SeqId
    token_ids: tuple[int, ...]  # the tokens to run this step
    start: int  # position of token_ids[0]: 0, or more after a prefix hit or an earlier chunk
    blocks: tuple[BlockId, ...]  # the sequence's block table after this step
    sample: bool = True  # false for a chunk that is not the last (E13)
    mask: Mask | None = None  # the tokens the sampled one may be (0049)

    def __post_init__(self) -> None:
        _require_tuple("token_ids", self.token_ids)
        _require_tuple("blocks", self.blocks)
        require_ints("seq, start and token ids", (self.seq, self.start, *self.token_ids))
        require_ints("block ids", self.blocks)
        if type(self.sample) is not bool:
            raise ValueError(f"sample must be a bool, got {self.sample!r}")
        _require_mask(self.mask)
        if self.mask is not None and not self.sample:
            raise ValueError("a mask needs a sampled prefill")
        if not self.token_ids:
            raise ValueError("a prefill step needs at least one token")
        if self.start < 0:
            raise ValueError("start must be non-negative")


@dataclass(frozen=True, slots=True)
class DecodePlan:
    """Decode one token for each sequence: input ``[B, 1]``."""

    seqs: tuple[SeqId, ...]  # batch order
    token_ids: tuple[int, ...]  # each sequence's last token, fed back
    blocks: tuple[tuple[BlockId, ...], ...]  # each sequence's block table after this step
    masks: tuple[Mask | None, ...] = ()  # none, or one per sequence (0049)

    def __post_init__(self) -> None:
        _require_tuple("seqs", self.seqs)
        _require_tuple("token_ids", self.token_ids)
        _require_tuple("blocks", self.blocks)
        _require_tuple("masks", self.masks)
        for mask in self.masks:
            _require_mask(mask)
        if self.masks and len(self.masks) != len(self.seqs):
            raise ValueError("one mask per sequence, or none")
        require_ints("seqs and token ids", (*self.seqs, *self.token_ids))
        for table in self.blocks:
            _require_tuple("a block table", table)
            require_ints("block ids", table)
        if not self.seqs:
            raise ValueError("a decode step needs at least one sequence")
        if len(self.seqs) != len(self.token_ids):
            raise ValueError("one input token per sequence")
        if len(self.seqs) != len(self.blocks):
            raise ValueError("one block table per sequence")
        if len(set(self.seqs)) != len(self.seqs):
            raise ValueError("a sequence appears twice in one decode step")


StepPlan = PrefillPlan | DecodePlan


@dataclass(frozen=True, slots=True)
class StepResult:
    tokens: tuple[int, ...]  # one per sampled row, in plan order; empty if nothing was sampled
    forward_ms: float  # taken after mx.eval (rule 4)
    total_ms: float


@runtime_checkable
class Runner(Protocol):
    def info(self) -> RunnerInfo: ...

    def add(self, seq: SeqId, sampling: SamplingParams) -> None:
        """Create the sequence's state: its KV and its own random state."""
        ...

    def execute(self, plan: StepPlan) -> StepResult:
        """Run one step. With ``sample`` set, a multi-token prefill samples once, at its end."""
        ...

    def release(self, seq: SeqId, freed: tuple[BlockId, ...]) -> None:
        """Free everything the runner holds for the sequence, and the contents of ``freed``:
        the blocks that became Free. A block still shared or Cached is not among them."""
        ...


class TemplateFunction(TypedDict):
    name: str
    arguments: dict[str, object]


class TemplateToolCall(TypedDict):
    """Hugging Face's shape for a call in an assistant message, so any chat template reads it."""

    type: Literal["function"]
    function: TemplateFunction


class TemplateMessage(TypedDict):
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: NotRequired[list[TemplateToolCall]]


class Detokenizer(Protocol):
    """One sequence's output tokens to text, streamed. Concatenated, its chunks are the
    tokenizer's decoding of every token added."""

    def add(self, token: int) -> str:
        """The text this token completes; empty while a character is still incomplete."""
        ...

    def flush(self) -> str:
        """The text held back, with any unfinished character as U+FFFD, at the end."""
        ...


class Tokenizer(Protocol):
    def render(
        self,
        messages: Sequence[TemplateMessage],
        template_kwargs: Mapping[str, object],
        *,
        tools: Sequence[Mapping[str, object]],
    ) -> tuple[int, ...]:
        """Apply the model's chat template with a generation prompt, then tokenize. With no
        tools the prompt is the one a template given none makes."""
        ...

    def detokenizer(self) -> Detokenizer:
        """A new streaming detokenizer for one sequence."""
        ...

    def token_bytes(self) -> Sequence[bytes]:
        """Each token id's bytes, indexed by id: what a token can cost a client to send."""
        ...
