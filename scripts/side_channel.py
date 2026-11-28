"""E12's demonstration (decision 0039): does a probe tell whether another client sent a prefix?

Each trial makes a fresh random secret of ``n`` one-token words. The victim sends it with
its own question. Then the attacker sends, at random, the same secret or a fresh one of
the same length, with another question, and guesses from TTFT and, apart, from
``cached_tokens``. The TTFT threshold is the midpoint of two medians the attacker measures
first in its own namespace: a fresh prefix, then the same prefix again.

    uv run ullm serve --port 8000
    uv run python scripts/side_channel.py --port 8000 --out bench/results/m3/side-channel
"""

import argparse
import json
import math
import random
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import httpx2
from bench.conditions import environment

# Each is one token with a leading space in Qwen3's tokenizer, so n words are n tokens.
WORDS: Final = [
    "time",
    "year",
    "people",
    "way",
    "day",
    "man",
    "thing",
    "woman",
    "life",
    "child",
    "world",
    "school",
    "state",
    "family",
    "student",
    "group",
    "country",
    "problem",
    "hand",
    "part",
    "place",
    "case",
    "week",
    "company",
    "system",
    "program",
    "question",
    "work",
    "government",
    "number",
    "night",
    "point",
    "home",
    "water",
    "room",
    "mother",
    "area",
    "money",
    "story",
    "fact",
    "month",
    "lot",
    "right",
    "study",
    "book",
    "eye",
    "job",
    "word",
    "business",
    "issue",
    "side",
    "kind",
    "head",
    "house",
    "service",
    "friend",
    "father",
    "power",
    "hour",
    "game",
    "line",
    "end",
    "member",
    "law",
    "car",
    "city",
    "community",
    "name",
    "president",
    "team",
    "minute",
    "idea",
    "kid",
    "body",
    "information",
    "back",
    "parent",
    "face",
    "others",
    "level",
    "office",
    "door",
    "health",
    "person",
    "art",
    "war",
    "history",
    "party",
    "result",
    "change",
    "morning",
    "reason",
    "research",
    "girl",
    "guy",
    "moment",
    "air",
    "teacher",
    "force",
    "education",
]

LENGTHS: Final = (32, 256, 1024)
TRIALS: Final = 40  # per condition and length, half of them positive
CALIBRATION: Final = 10  # miss-then-hit pairs per condition and length
SEED: Final = 0


@dataclass(frozen=True, slots=True)
class Condition:
    name: str
    victim: str | None
    attacker: str | None


CONDITIONS: Final = (
    Condition("no salt", None, None),
    Condition("different salts", "victim-tenant", "attacker-tenant"),
    Condition("same salt", "one-tenant", "one-tenant"),
)


@dataclass(frozen=True, slots=True)
class Probe:
    condition: str
    length: int
    kind: str  # "miss" or "hit" for calibration, "probe" for a trial
    positive: bool  # the victim sent this prefix (a calibration hit: the attacker did)
    ttft_ms: float
    cached_tokens: int
    prompt_tokens: int


def secret(rng: random.Random, length: int) -> str:
    return "".join(" " + rng.choice(WORDS) for _ in range(length))


def ask(
    client: httpx2.Client, model: str, prefix: str, question: str, salt: str | None
) -> tuple[float, int, int]:
    """TTFT in ms (to the first chunk with text or a finish reason), cached and prompt tokens."""
    body: dict[str, object] = {
        "model": model,
        "messages": [{"role": "user", "content": f"Notes:{prefix}\n\nQuestion: {question}"}],
        "max_tokens": 1,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if salt is not None:
        body["cache_salt"] = salt
    first: float | None = None
    usage: dict[str, object] | None = None
    start = time.perf_counter()
    with client.stream("POST", "/v1/chat/completions", json=body) as reply:
        if reply.status_code != 200:
            raise RuntimeError(f"HTTP {reply.status_code}: {reply.read().decode()}")
        for line in reply.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            event = json.loads(line.removeprefix("data: "))
            for choice in event.get("choices", []):
                if first is None and (
                    choice["delta"].get("content") or choice.get("finish_reason")
                ):
                    first = time.perf_counter()
            usage = event.get("usage") or usage
    if first is None or usage is None:
        raise RuntimeError("the reply had no token or no usage")
    details = usage["prompt_tokens_details"]
    assert isinstance(details, dict)
    return (first - start) * 1000, int(details["cached_tokens"]), int(str(usage["prompt_tokens"]))


def run(
    client: httpx2.Client,
    *,
    lengths: Sequence[int] = LENGTHS,
    trials: int = TRIALS,
    calibration: int = CALIBRATION,
    seed: int = SEED,
) -> list[Probe]:
    model = client.get("/v1/models").json()["data"][0]["id"]
    rng = random.Random(seed)
    ask(client, model, secret(rng, 8), "warm up.", None)
    probes: list[Probe] = []
    for length in lengths:
        for c in CONDITIONS:
            for _ in range(calibration):
                prefix = secret(rng, length)
                for kind in ("miss", "hit"):
                    t, cached, n = ask(client, model, prefix, f"calibrate {kind}.", c.attacker)
                    probes.append(Probe(c.name, length, kind, kind == "hit", t, cached, n))
            positives = [i < trials // 2 for i in range(trials)]
            rng.shuffle(positives)
            for positive in positives:
                sent = secret(rng, length)
                ask(client, model, sent, "what do these notes say?", c.victim)
                guess = sent if positive else secret(rng, length)
                t, cached, n = ask(client, model, guess, "how many notes are there?", c.attacker)
                probes.append(Probe(c.name, length, "probe", positive, t, cached, n))
    return probes


def threshold_ms(probes: Sequence[Probe]) -> float:
    """The midpoint of the calibration medians: below it, the attacker guesses a hit."""
    miss = statistics.median(p.ttft_ms for p in probes if p.kind == "miss")
    hit = statistics.median(p.ttft_ms for p in probes if p.kind == "hit")
    return (miss + hit) / 2


def wilson(correct: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """The Wilson score interval for a proportion, 95% by default."""
    if n == 0:
        raise ValueError("no trials")
    p = correct / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


@dataclass(frozen=True, slots=True)
class Row:
    condition: str
    length: int
    trials: int
    threshold_ms: float
    ttft_correct: int
    cached_correct: int
    median_positive_ms: float
    median_negative_ms: float


def rows(probes: Sequence[Probe]) -> list[Row]:
    out = []
    for condition, length in dict.fromkeys((p.condition, p.length) for p in probes):
        group = [p for p in probes if (p.condition, p.length) == (condition, length)]
        trials = [p for p in group if p.kind == "probe"]
        cut = threshold_ms(group)
        out.append(
            Row(
                condition=condition,
                length=length,
                trials=len(trials),
                threshold_ms=cut,
                ttft_correct=sum((p.ttft_ms < cut) == p.positive for p in trials),
                cached_correct=sum((p.cached_tokens > 0) == p.positive for p in trials),
                median_positive_ms=statistics.median(p.ttft_ms for p in trials if p.positive),
                median_negative_ms=statistics.median(p.ttft_ms for p in trials if not p.positive),
            )
        )
    return out


def _accuracy(correct: int, n: int) -> str:
    low, high = wilson(correct, n)
    return f"{correct}/{n} = {correct / n:.2f} [{low:.2f}, {high:.2f}]"


def summary(table: Sequence[Row]) -> str:
    lines = [
        "| Condition | Secret tokens | TTFT guess | `cached_tokens` guess "
        "| Threshold ms | Median TTFT ms, sent / not sent |",
        "|---|---|---|---|---|---|",
    ]
    for r in table:
        lines.append(
            f"| {r.condition} | {r.length} | {_accuracy(r.ttft_correct, r.trials)} "
            f"| {_accuracy(r.cached_correct, r.trials)} | {r.threshold_ms:.1f} "
            f"| {r.median_positive_ms:.1f} / {r.median_negative_ms:.1f} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True, help="a directory that does not exist")
    args = parser.parse_args(argv)
    if args.out.exists():
        sys.exit(f"{args.out} exists; give a new directory")
    started = datetime.now(UTC)
    with httpx2.Client(base_url=f"http://127.0.0.1:{args.port}", timeout=120) as client:
        probes = run(client)
    env = environment(used_powermetrics=False, started=started)
    args.out.mkdir(parents=True)
    (args.out / "env.json").write_text(env.model_dump_json(indent=2) + "\n")
    with (args.out / "raw.jsonl").open("w") as f:
        for p in probes:
            f.write(json.dumps(asdict(p)) + "\n")
    text = summary(rows(probes))
    (args.out / "summary.md").write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
