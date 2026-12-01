"""C2 on the router's stream: the Go fan-in's committed frames parse as v1 frames (decision 0050).

The Go test ``TestTheRoutersFramesAreTheCommittedOnes`` fails when the router writes other
frames than this file holds, so the two sides cannot drift apart."""

from pathlib import Path

from ullm.telemetry import events as ev

FRAMES = Path(__file__).parents[2] / "router/internal/telemetry/testdata/frames.jsonl"


def test_the_routers_frames_are_c2_frames() -> None:
    frames = [ev.Frame.model_validate_json(line) for line in FRAMES.read_text().splitlines()]
    kinds = {type(e) for f in frames for e in f.events}
    assert {ev.Hello, ev.RouterReplica, ev.RouterDecision} <= kinds
    assert {f.replica for f in frames} == {"127.0.0.1:8001", "router"}
