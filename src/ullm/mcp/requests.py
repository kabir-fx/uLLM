"""The MCP server's view of requests, folded from the telemetry stream (decision 0052).

No endpoint lists requests: they exist only as ``req.*`` events. State is keyed by the
frame's tag, the replica's address behind the router, so two replicas' rids never meet.
"""

from collections import deque
from dataclasses import dataclass, field
from typing import Final, Literal

from pydantic import BaseModel

from ullm.telemetry import events as ev

RECENT: Final = 100


class ActiveRequest(BaseModel):
    rid: str
    replica: str
    state: Literal["waiting", "running"]
    prompt_tokens: int
    max_tokens: int
    age_ms: float  # at the replica's newest frame


class EndedRequest(BaseModel):
    rid: str
    replica: str
    reason: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int | None  # None when aborted
    ttft_ms: float | None
    e2e_ms: float | None


class ReplicaState(BaseModel):
    hello: ev.Hello
    limits: ev.Limits  # hello's, or the newest limits event since


@dataclass
class _Open:
    arrived: ev.ReqArrived
    state: Literal["waiting", "running"] = "waiting"


@dataclass
class _Tag:
    now: float = 0.0
    state: ReplicaState | None = None
    open: dict[str, _Open] = field(default_factory=dict)


class Requests:
    def __init__(self) -> None:
        self._tags: dict[str, _Tag] = {}
        self._recent: deque[EndedRequest] = deque(maxlen=RECENT)

    def fold(self, frame: ev.Frame) -> None:
        tag = self._tags.setdefault(frame.replica, _Tag())
        tag.now = max(tag.now, frame.t)
        for event in frame.events:
            self._apply(frame.replica, tag, event)

    def active(self) -> list[ActiveRequest]:
        return [
            ActiveRequest(
                rid=rid,
                replica=name,
                state=o.state,
                prompt_tokens=o.arrived.prompt_tokens,
                max_tokens=o.arrived.max_tokens,
                age_ms=tag.now - o.arrived.t,
            )
            for name, tag in self._tags.items()
            for rid, o in tag.open.items()
        ]

    def recent(self, limit: int) -> list[EndedRequest]:
        """The newest ``limit`` ended requests, newest first."""
        return list(reversed(self._recent))[:limit]

    def replicas(self) -> dict[str, ReplicaState]:
        return {name: tag.state for name, tag in self._tags.items() if tag.state is not None}

    def _apply(self, name: str, tag: _Tag, event: ev.Event) -> None:
        match event:
            case ev.Hello():
                tag.state = ReplicaState(hello=event, limits=event.limits)
                tag.open.clear()
            case ev.LimitsChanged() if tag.state is not None:
                tag.state = tag.state.model_copy(update={"limits": event.limits})
            case ev.ReqArrived():
                tag.open[event.rid] = _Open(event)
            case ev.ReqAdmitted() if event.rid in tag.open:
                tag.open[event.rid].state = "running"
            case ev.ReqPreempted() if event.rid in tag.open:
                tag.open[event.rid].state = "waiting"
            case ev.ReqFinished() if event.rid in tag.open:
                arrived = tag.open.pop(event.rid).arrived
                self._recent.append(
                    EndedRequest(
                        rid=event.rid,
                        replica=name,
                        reason=event.reason,
                        prompt_tokens=arrived.prompt_tokens,
                        completion_tokens=event.usage.completion_tokens,
                        cached_tokens=event.usage.cached_tokens,
                        ttft_ms=event.timings.ttft_ms,
                        e2e_ms=event.timings.e2e_ms,
                    )
                )
            case ev.ReqAborted() if event.rid in tag.open:
                arrived = tag.open.pop(event.rid).arrived
                self._recent.append(
                    EndedRequest(
                        rid=event.rid,
                        replica=name,
                        reason=event.reason,
                        prompt_tokens=arrived.prompt_tokens,
                        completion_tokens=event.completion_tokens,
                        cached_tokens=None,
                        ttft_ms=None,
                        e2e_ms=None,
                    )
                )
