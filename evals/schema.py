"""The shape of an eval run's results (Q5 and Q6, decisions 0036 and 0045): ``result.json``
holds one ``EvalResult``, ``items.jsonl`` one ``ItemResult`` per GSM8K item, and
``tool_items.jsonl`` one ``ToolItemResult`` per BFCL item."""

from collections.abc import Sequence
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Perplexity(Frozen):
    window: int  # tokens per window; the first of each is context only
    windows: int
    tokens: int  # tokens scored: windows * (window - 1)
    mean_nll: float  # nats per token
    perplexity: float
    standard_error: float  # of the perplexity, by the delta method


FinishReason = Literal["stop", "length"]


class ItemResult(Frozen):
    index: int
    gold: str
    answer: str | None  # None: no number in a closed \boxed{}
    correct: bool
    finish_reason: FinishReason
    completion_tokens: int
    reply: str


class ExactMatch(Frozen):
    items: int
    correct: int
    score: float
    no_answer: int
    truncated: int  # stopped by max_tokens
    output_tokens: int
    wall_s: float  # first send to last reply, one request at a time
    output_tok_s: float
    server_peak_footprint_bytes: int | None  # None: footprint could not read the server

    @classmethod
    def of(
        cls, items: Sequence[ItemResult], wall_s: float, server_peak_footprint_bytes: int | None
    ) -> "ExactMatch":
        correct = sum(i.correct for i in items)
        tokens = sum(i.completion_tokens for i in items)
        return cls(
            items=len(items),
            correct=correct,
            score=correct / len(items),
            no_answer=sum(i.answer is None for i in items),
            truncated=sum(i.finish_reason == "length" for i in items),
            output_tokens=tokens,
            wall_s=wall_s,
            output_tok_s=tokens / wall_s,
            server_peak_footprint_bytes=server_peak_footprint_bytes,
        )


ToolOutcome = Literal[
    "valid",  # every call parsed and matched its tool's schema
    "off_schema",  # every call parsed, and one broke its tool's schema
    "no_call",  # no call and no block
    # A block the server returned as content, named as ullm.server.tools names it:
    "invalid_json",
    "unknown_tool",
    "missing_argument",
    "unclosed",
]


class Call(Frozen):
    name: str
    arguments: str  # the JSON text the server returned


class ToolItemResult(Frozen):
    id: str  # BFCL's
    outcome: ToolOutcome
    calls: tuple[Call, ...]
    errors: tuple[str, ...]  # why each call off its schema broke it
    finish_reason: Literal["stop", "length", "tool_calls"]
    completion_tokens: int
    content: str | None


class ToolCallValidity(Frozen):
    items: int
    valid: int
    score: float
    outcomes: dict[ToolOutcome, int]  # every outcome, zeros included
    output_tokens: int
    wall_s: float  # first send to last reply, one request at a time

    @classmethod
    def of(cls, items: Sequence[ToolItemResult], wall_s: float) -> "ToolCallValidity":
        outcomes = {o: sum(i.outcome == o for i in items) for o in get_args(ToolOutcome)}
        return cls(
            items=len(items),
            valid=outcomes["valid"],
            score=outcomes["valid"] / len(items),
            outcomes=outcomes,
            output_tokens=sum(i.completion_tokens for i in items),
            wall_s=wall_s,
        )


class EvalResult(Frozen):
    model: str  # a key of ullm.models.MODELS
    repo: str
    revision: str
    dtype: Literal["bf16", "8bit", "4bit"]
    datasets: dict[str, str]  # file under evals/datasets/ -> sha256
    prompt_suffix: str
    max_tokens: int
    chat_template_kwargs: dict[str, bool]
    perplexity: Perplexity
    exact_match: ExactMatch
    tool_calls: ToolCallValidity | None = None  # None in the runs made before M6-T2


class GateSetup(Frozen):
    """What a CI gate run asked, and of which model (Q7, decision 0043)."""

    model: str  # a key of ullm.models.MODELS
    items: tuple[int, ...]  # GSM8K indices, in the order asked
    datasets: dict[str, str]
    prompt_suffix: str
    max_tokens: int
    chat_template_kwargs: dict[str, bool]


class GateResult(Frozen):
    setup: GateSetup
    exact_match: ExactMatch
