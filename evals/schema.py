"""The shape of an eval run's results (Q5 and Q6, decisions 0036, 0047 and 0048):
``result.json`` holds one ``EvalResult``, ``items.jsonl`` one ``ItemResult`` per GSM8K item, and
``tool_items.jsonl`` one ``ToolItemResult`` per BFCL item. A structured-output run's
``structured.json`` holds one ``StructuredResult``, and a throughput run's ``throughput.json``
one ``StructuredThroughput``."""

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


SchemaOutcome = Literal[
    "valid",  # parses, and the schema accepts it
    "invalid",  # parses, and the schema refuses it
    "not_json",  # ended by the model, and is not one JSON value
    "truncated",  # stopped by max_tokens
    "refused",  # the server answered 400: llguidance could not compile the schema
]


class SchemaItemResult(Frozen):
    id: str  # JSONSchemaBench's unique_id
    outcome: SchemaOutcome
    errors: tuple[str, ...]  # why the schema refused it, or why the server did
    finish_reason: Literal["stop", "length"] | None  # None when refused
    completion_tokens: int
    content: str | None
    valid_in_fence: bool = False  # not_json, but valid inside one ```json fence


class SchemaValidity(Frozen):
    items: int
    valid: int
    score: float  # valid over every item, refused ones included
    outcomes: dict[SchemaOutcome, int]  # every outcome, zeros included
    valid_in_fence: int  # not_json replies a markdown fence around valid JSON explains
    output_tokens: int
    wall_s: float  # first send to last reply, one request at a time

    @classmethod
    def of(cls, items: Sequence[SchemaItemResult], wall_s: float) -> "SchemaValidity":
        outcomes = {o: sum(i.outcome == o for i in items) for o in get_args(SchemaOutcome)}
        return cls(
            items=len(items),
            valid=outcomes["valid"],
            score=outcomes["valid"] / len(items),
            outcomes=outcomes,
            valid_in_fence=sum(i.valid_in_fence for i in items),
            output_tokens=sum(i.completion_tokens for i in items),
            wall_s=wall_s,
        )


class StructuredResult(Frozen):
    model: str  # a key of ullm.models.MODELS
    repo: str
    revision: str
    dtype: Literal["bf16", "8bit", "4bit"]
    datasets: dict[str, str]  # file under evals/datasets/ -> sha256
    system_prompt: str
    max_tokens: int
    chat_template_kwargs: dict[str, bool]
    constrained: SchemaValidity  # response_format json_schema
    free: SchemaValidity  # response_format text, the same prompt
    tools_required: ToolCallValidity  # BFCL with tool_choice required


class Latency(Frozen):
    p50_ms: float
    p99_ms: float


class ThroughputSide(Frozen):
    requests: int
    output_tokens: int
    wall_s: float  # first send to last reply
    output_tok_s: float
    ttft: Latency
    tpot: Latency  # over replies of two or more tokens
    outcomes: dict[SchemaOutcome, int]


class StructuredThroughput(Frozen):
    model: str
    concurrency: int
    max_num_seqs: int
    max_tokens: int
    constrained: ThroughputSide
    free: ThroughputSide
