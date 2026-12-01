"""The workload file (B2), the files of a C5 run directory (decision 0013), and the group file
and the files of a session directory (decision 0016)."""

from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, model_validator

from ullm.models import DEFAULT_MODEL, MODELS

CONFIG = "config.json"
ENV = "env.json"
RAW = "raw.jsonl"
METRICS = "metrics.txt"
POWERMETRICS = "powermetrics.plist"
POWERMETRICS_GZ = "powermetrics.plist.gz"
TARGET_LOG = "target.log"
SUMMARY = "summary.md"
CHART = "latency.svg"

GROUP = "group.json"
PLAN = "plan.json"
PROBES = "probes.jsonl"
SESSION = "session.json"
TWIN = "-twin"
FIRST_PORT = 8100
# The request fields every target gets alike (rule 7); a field one target alone gets may not
# replace them.
COMMON_FIELDS = (
    "model",
    "messages",
    "max_tokens",
    "temperature",
    "stream",
    "stream_options",
    "chat_template_kwargs",
)


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Message(Frozen):
    role: Literal["system", "user", "assistant"]
    content: str


class WorkloadRequest(Frozen):
    id: str
    messages: tuple[Message, ...]
    max_tokens: int = Field(gt=0)
    prompt_tokens: int = Field(gt=0, description="the rendered prompt's length, thinking off")

    def prompt_fields(self) -> dict[str, JsonValue]:
        return {"messages": [m.model_dump() for m in self.messages]}


class Source(Frozen):
    dataset: str
    revision: str
    file: str
    licence: str


class Workload(Frozen):
    name: str
    source: Source
    tokenizer: str = Field(description="the model repo and revision that counted prompt_tokens")
    chat_template_kwargs: dict[str, bool]
    seed: int
    requests: tuple[WorkloadRequest, ...]


def load_workload(path: Path) -> Workload:
    return Workload.model_validate_json(path.read_text())


class TraceRequest(Frozen):
    """One request of a recorded agent session (decision 0051). The prompt fields are the
    agent's, verbatim; ``ullm serve``'s request model checked them when the trace was
    converted."""

    id: str
    session: int = Field(ge=1)
    turn: int = Field(ge=1)
    offset_s: float = Field(ge=0, description="arrival after the trace's first request")
    messages: tuple[dict[str, JsonValue], ...] = Field(min_length=1)
    tools: tuple[dict[str, JsonValue], ...] = ()
    tool_choice: JsonValue = None
    max_tokens: int = Field(gt=0)
    prompt_tokens: int = Field(gt=0, description="the rendered prompt's length, thinking off")

    def prompt_fields(self) -> dict[str, JsonValue]:
        fields: dict[str, JsonValue] = {"messages": list(self.messages)}
        if self.tools:
            fields["tools"] = list(self.tools)
        if self.tool_choice is not None:
            fields["tool_choice"] = self.tool_choice
        return fields


class Capture(Frozen):
    """How a trace was recorded: what to rerun to record another like it."""

    agent: str
    model: str
    commit: str = Field(description="the uLLM commit the agent worked on")
    tasks: tuple[str, ...]
    script: str


class TraceWorkload(Frozen):
    """Workload D (B2): recorded agent sessions, replayed at their recorded offsets."""

    kind: Literal["trace"]
    name: str
    capture: Capture
    tokenizer: str = Field(description="the model repo and revision that counted prompt_tokens")
    chat_template_kwargs: dict[str, bool]
    requests: tuple[TraceRequest, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _in_arrival_order(self) -> Self:
        offsets = [r.offset_s for r in self.requests]
        if offsets != sorted(offsets):
            raise ValueError("a trace lists its requests in arrival order")
        return self


AnyRequest = WorkloadRequest | TraceRequest
_ANY_WORKLOAD: TypeAdapter[Workload | TraceWorkload] = TypeAdapter(Workload | TraceWorkload)


def load_any(path: Path) -> Workload | TraceWorkload:
    return _ANY_WORKLOAD.validate_json(path.read_text())


class RunConfig(Frozen):
    target: str
    base_url: str
    launch: str | None
    served_model: str
    workload: str
    workload_sha256: str
    requests: int
    concurrency: int
    repeats: int
    warmup: int
    cooldown_s: float
    temperature: float
    chat_template_kwargs: dict[str, bool]
    extra_body: dict[str, JsonValue] = Field(
        default_factory=dict, description="request fields this target alone got"
    )
    smoke: bool


class Power(Frozen):
    on_ac: bool | None
    battery_percent: int | None
    low_power_mode: bool | None
    charging: bool | None
    lid_open: bool | None


class RunEnv(Frozen):
    commit: str
    dirty: bool
    chip: str
    cores: int
    memory_gb: float
    macos: str
    python: str
    libraries: dict[str, str]
    power: Power
    powermetrics: bool
    containers: int | None = Field(description="running Docker containers; None: no daemon")
    top_processes: tuple[str, ...]
    started: str
    ended: str


class Usage(Frozen):
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int | None = Field(default=None, description="None: the target did not say")


class Sent(Frozen):
    """One request as the load generator saw it. ``sent_unix`` is the wall clock, the clock
    powermetrics stamps; chunk and end times are ms after the send, on ``perf_counter``."""

    id: str
    sent_unix: float
    chunk_ms: tuple[float, ...]
    end_ms: float
    usage: Usage | None
    finish_reason: str | None
    error: str | None


class RequestRecord(Frozen):
    """One line of raw.jsonl. Times are seconds from run start, chunk times ms after send."""

    phase: Literal["warmup", "measure"]
    repeat: int
    id: str
    sent_s: float
    chunk_ms: tuple[float, ...]
    end_ms: float
    usage: Usage | None
    finish_reason: str | None
    error: str | None


class EngineSpec(Frozen):
    """One server of a group. ``launch`` may hold ``{model}``, the pinned snapshot's path,
    ``{port}``, ``{out}``, the session directory, ``{name}``, the server's name (the twin's
    differs from the baseline's), and in a per-chunk group ``{block}``; it runs through shlex,
    never a shell."""

    name: str
    launch: str
    model: str | None = Field(description='the id to send; "{model}" is the snapshot path')
    extra_body: dict[str, JsonValue] = Field(default_factory=dict)
    footprint_gb: float = Field(gt=0, description="limit on this server's peak footprint")
    health: str = Field(default="/health", description="the path that answers 200 when ready")
    own_template: bool = Field(
        default=False, description="renders its own chat template: prompt lengths not gated"
    )

    @model_validator(mode="after")
    def _no_common_field(self) -> Self:
        if clash := sorted(self.extra_body.keys() & set(COMMON_FIELDS)):
            raise ValueError(f"{self.name}: extra_body replaces fields every target gets: {clash}")
        return self


class Gates(Frozen):
    twin_tpot_peak: float = Field(gt=0, description="largest |twin TPOT median ratio - 1|")
    twin_tpot_sustained: float = Field(gt=0)


class InOrder(Frozen):
    """A plan for workload C (decision 0042): each block is the whole workload in file order,
    and the warm-up is the first ``warmup_per_chunk`` requests of ``warmup_workload``."""

    blocks: int = Field(ge=1)
    warmup_workload: str


class Group(Frozen):
    """Everything fixed before a session, committed before its first request. The twin is not
    listed: every session starts the baseline twice."""

    name: str
    concurrency: int = Field(ge=1)
    servers: Literal["resident", "per_chunk"]
    prompts_per_chunk: int = Field(ge=2, description="strata per block; unread with in_order")
    warmup_per_chunk: int = Field(ge=1)
    seed: int
    baseline: EngineSpec
    engines: tuple[EngineSpec, ...]
    gates: Gates
    in_order: InOrder | None = None
    pace: Literal["closed", "open", "recorded"] = Field(
        default="closed",
        description="open: Poisson arrivals at rate_per_s; recorded: a trace at its offsets; "
        "warm-ups stay closed",
    )
    rate_per_s: float | None = Field(default=None, gt=0)
    model: str = Field(default=DEFAULT_MODEL.key, description="the registry key {model} names")

    @model_validator(mode="after")
    def _names(self) -> Self:
        names = [self.baseline.name, *(e.name for e in self.engines)]
        if len(set(names)) != len(names):
            raise ValueError(f"engine names repeat: {names}")
        if any(n.endswith(TWIN) for n in names):
            raise ValueError(f"no engine name may end in {TWIN!r}: the session derives the twin")
        return self

    @model_validator(mode="after")
    def _recorded_needs_in_order(self) -> Self:
        if self.pace == "recorded" and self.in_order is None:
            raise ValueError("a recorded pace replays the whole trace each block: set in_order")
        return self

    @model_validator(mode="after")
    def _rate_iff_open(self) -> Self:
        if (self.pace == "open") != (self.rate_per_s is not None):
            raise ValueError("rate_per_s is set for an open pace, and only for it")
        return self

    @model_validator(mode="after")
    def _baseline_renders_the_workload(self) -> Self:
        if self.baseline.own_template:
            raise ValueError("the baseline anchors every ratio: it may not render its own template")
        return self

    @model_validator(mode="after")
    def _known_model(self) -> Self:
        if self.model not in MODELS:
            raise ValueError(f"{self.model!r} is not a registry model: {sorted(MODELS)}")
        return self

    @model_validator(mode="after")
    def _block_per_chunk(self) -> Self:
        if self.servers == "resident" and any("{block}" in s.launch for s in self.servers_in_order):
            raise ValueError(
                "a resident server starts before any block: no launch may name {block}"
            )
        return self

    @property
    def twin(self) -> EngineSpec:
        return self.baseline.model_copy(update={"name": self.baseline.name + TWIN})

    @property
    def servers_in_order(self) -> tuple[EngineSpec, ...]:
        """Baseline, twin, then the others; a server's port is ``FIRST_PORT`` plus its index."""
        return (self.baseline, self.twin, *self.engines)


class SessionRecord(Frozen):
    """One line of a session's raw.jsonl. Block -1 holds a resident session's liveness
    requests, sent before the first block."""

    engine: str
    block: int
    pos: int = Field(description="the engine's place in the block's order; -1 with block -1")
    phase: Literal["liveness", "warmup", "measure"]
    sent: Sent


class Probe(Frozen):
    """One line of probes.jsonl: the machine after a chunk, or before any server starts."""

    at_unix: float
    block: int
    engine: str | None = Field(description="whose chunk just ended; None only on the first line")
    footprint_bytes: int | None = Field(description="phys_footprint over its process group")
    peak_bytes: int | None = Field(description="phys_footprint_peak, summed the same way")
    swap_used_bytes: int
    power: Power

    @model_validator(mode="after")
    def _memory_needs_an_engine(self) -> Self:
        # A probe that names an engine may still lack its footprint, when the server is gone;
        # the memory gate then fails.
        if self.engine is None and (self.footprint_bytes, self.peak_bytes) != (None, None):
            raise ValueError("a probe has footprints only when it names an engine")
        return self


class SessionInfo(Frozen):
    """session.json, written last, however the session ended."""

    served_models: dict[str, str]
    smoke: bool
    settle_s: float
    started_unix: float
    ended_unix: float
    blocks_planned: int
    blocks_run: int
    ended: Literal["completed", "failed request", "interrupted"]
