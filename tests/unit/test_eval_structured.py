"""Q6's structured-output scoring (decision 0048)."""

import pytest
from evals import data
from evals.data import SchemaItem
from evals.schema import SchemaItemResult, SchemaValidity
from evals.structured import SYSTEM_PROMPT, _side, _Streamed, body, label, valid_in_fence

PERSON = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


@pytest.mark.parametrize(
    ("finish", "content", "outcome"),
    [
        ("stop", '{"name": "Ada"}', "valid"),
        ("stop", '{"age": 3}', "invalid"),
        ("stop", '```json\n{"name": "Ada"}\n```', "not_json"),
        ("length", '{"name": "Ada"}', "truncated"),
        ("length", '{"na', "truncated"),
    ],
)
def test_a_reply_is_labelled_by_how_it_ended_then_by_the_schema(
    finish: str, content: str, outcome: str
) -> None:
    assert label(PERSON, finish, content)[0] == outcome


def test_an_invalid_reply_says_why() -> None:
    assert label(PERSON, "stop", "{}") == ("invalid", ("'name' is a required property",))


def test_a_schema_is_checked_by_the_draft_it_names() -> None:
    draft4 = {
        "$schema": "http://json-schema.org/draft-04/schema#",
        "maximum": 3,
        "exclusiveMaximum": True,
    }
    assert label(draft4, "stop", "3")[0] == "invalid"
    assert label({"maximum": 3}, "stop", "3")[0] == "valid"


def test_validity_counts_refused_items_against_the_score() -> None:
    def item(outcome: str) -> SchemaItemResult:
        return SchemaItemResult.model_validate(
            {
                "id": outcome,
                "outcome": outcome,
                "errors": [],
                "finish_reason": None if outcome == "refused" else "stop",
                "completion_tokens": 0 if outcome == "refused" else 4,
                "content": None,
            }
        )

    fenced = item("not_json").model_copy(update={"valid_in_fence": True})
    v = SchemaValidity.of([item("valid"), item("valid"), item("refused"), fenced], 2.0)
    assert v.valid_in_fence == 1
    assert (v.items, v.valid, v.score, v.output_tokens) == (4, 2, 0.5, 12)
    assert v.outcomes == {"valid": 2, "invalid": 0, "not_json": 1, "truncated": 0, "refused": 1}


def test_the_set_is_the_first_100_of_each_split_in_order() -> None:
    items = data.jsonschemabench()
    assert len(items) == 200
    assert len({i.id for i in items}) == 200
    assert all(isinstance(i.schema, dict) for i in items)


def test_the_prompt_is_the_benchmarks_instruction_then_the_schema() -> None:
    item = SchemaItem("x", PERSON)
    free, constrained = body("m", item, False), body("m", item, True)
    assert free["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert free["messages"] == constrained["messages"]
    assert free["response_format"] == {"type": "text"}
    assert constrained["response_format"]["json_schema"]["schema"] == PERSON
    assert (free["temperature"], free["chat_template_kwargs"]) == (0.0, {"enable_thinking": False})


def test_tpot_is_the_gap_between_first_and_last_chunk_over_the_tokens_after_the_first() -> None:
    def streamed(chunks: list[float], tokens: int, content: str) -> _Streamed:
        s = _Streamed()
        s.chunk_ms, s.completion_tokens, s.content, s.finish_reason = (
            chunks,
            tokens,
            content,
            "stop",
        )
        return s

    item = SchemaItem("x", PERSON)
    side = _side(
        [
            (item, streamed([100.0, 110.0, 130.0], 3, '{"name": "a"}')),
            (item, streamed([50.0, 90.0], 2, "{}")),
        ],
        wall_s=1.0,
    )
    assert (side.ttft.p50_ms, side.ttft.p99_ms) == (50.0, 100.0)
    assert (side.tpot.p50_ms, side.tpot.p99_ms) == (15.0, 40.0)
    assert (side.output_tokens, side.output_tok_s) == (5, 5.0)
    assert (side.outcomes["valid"], side.outcomes["invalid"]) == (1, 1)


@pytest.mark.parametrize(
    ("content", "fenced"),
    [
        ('```json\n{"name": "Ada"}\n```', True),
        ('```\n{"name": "Ada"}\n```\n', True),
        ('```json\n{"age": 3}\n```', False),
        ('Here:\n```json\n{"name": "Ada"}\n```', False),
    ],
)
def test_a_fence_around_valid_json_is_counted_apart(content: str, fenced: bool) -> None:
    assert label(PERSON, "stop", content)[0] == "not_json"
    assert valid_in_fence(PERSON, content) is fenced


def test_a_refused_schema_counts_as_refused_and_adds_no_tokens_or_latency() -> None:
    refused = _Streamed()
    refused.refused = True
    ok = _Streamed()
    ok.chunk_ms, ok.completion_tokens, ok.content, ok.finish_reason = [10.0, 30.0], 2, "{}", "stop"
    item = SchemaItem("x", {"type": "object"})
    side = _side([(item, refused), (item, ok)], wall_s=1.0)
    assert (side.outcomes["refused"], side.outcomes["valid"]) == (1, 1)
    assert (side.requests, side.output_tokens) == (2, 2)
    assert (side.ttft.p99_ms, side.tpot.p99_ms) == (10.0, 20.0)
