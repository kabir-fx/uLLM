"""A3: llguidance grammars for JSON and tool calls (decision 0049)."""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

import pytest
from llguidance import LLTokenizer, TokenizerWrapper

from ullm.runner.base import Constraint, ConstraintFailed, mask_allows, mask_bytes
from ullm.server.grammar import GrammarError, Grammars, JsonSchema, ToolCalls

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

EOS = 256


class _Bytes:
    """Token b is byte b; 256 is the end token."""

    eos_token_id = EOS
    bos_token_id = None
    tokens: Sequence[bytes] = [bytes([b]) for b in range(256)] + [b"</s>"]
    special_token_ids: Sequence[int] = [EOS]

    def __call__(self, text: bytes) -> list[int]:
        return list(text)


@pytest.fixture(scope="module")
def grammars() -> Grammars:
    return Grammars(LLTokenizer(TokenizerWrapper(_Bytes())))


def _allowed(constraint: Constraint, vocab: int = EOS + 1) -> list[int]:
    mask = constraint.allowed()
    assert len(mask) == mask_bytes(vocab)
    return [t for t in range(vocab) if mask_allows(mask, t)]


def _accept_all(constraint: Constraint, tokens: list[int]) -> None:
    for token in tokens:
        constraint.accept(token)


def _write(constraint: Constraint, text: str) -> None:
    for token in text.encode():
        assert token in _allowed(constraint)
        constraint.accept(token)


PERSON = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}


def test_a_schema_allows_its_json_in_one_spelling_then_only_the_end(grammars: Grammars) -> None:
    constraint = grammars.compile(JsonSchema(PERSON))
    _write(constraint, '{"name": "Ada"}')
    assert _allowed(constraint) == [EOS]


@pytest.mark.parametrize("text", ['{"name":"Ada"}', '{\n"name"', '{"age": 3}'])
def test_a_schema_refuses_other_spellings_and_other_keys(grammars: Grammars, text: str) -> None:
    constraint = grammars.compile(JsonSchema(PERSON))
    with pytest.raises(ConstraintFailed):
        _accept_all(constraint, list(text.encode()))


def test_a_clients_x_guidance_cannot_loosen_the_spelling(grammars: Grammars) -> None:
    loose = PERSON | {"x-guidance": {"whitespace_flexible": True, "key_separator": ":"}}
    constraint = grammars.compile(JsonSchema(loose))
    with pytest.raises(ConstraintFailed):
        _accept_all(constraint, list(b'{\n"name"'))
    _write(grammars.compile(JsonSchema(loose)), '{"name": "Ada"}')


def test_any_json_object_is_a_schema_of_type_object(grammars: Grammars) -> None:
    constraint = grammars.compile(JsonSchema({"type": "object"}))
    assert _allowed(constraint) == [ord("{")]
    _write(constraint, '{"a": [1, true, null], "b": {}}')
    assert _allowed(constraint) == [EOS]


@pytest.mark.parametrize(
    "schema",
    [{"type": "object", "dependentSchemas": {"a": {}}}, {"type": "nothing"}],
    ids=["unimplemented", "unknown-type"],
)
def test_a_schema_llguidance_cannot_compile_is_a_grammar_error(
    grammars: Grammars, schema: dict[str, Any]
) -> None:
    with pytest.raises(GrammarError):
        grammars.compile(JsonSchema(schema))


def test_each_compile_gives_its_own_state(grammars: Grammars) -> None:
    first = grammars.compile(JsonSchema(PERSON))
    _write(first, '{"name"')
    second = grammars.compile(JsonSchema(PERSON))
    assert _allowed(second) == [ord("{")]


# The real tokenizer: <tool_call> is one token, so the grammar names it (0044).

WEATHER = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
TIME = {"type": "object", "properties": {"zone": {"type": "string"}}, "required": ["zone"]}


@pytest.fixture(scope="module")
def qwen3(mlx_loaded: "tuple[MLXRunner, MLXTokenizer]") -> tuple[Grammars, Any, int]:
    runner, tokenizer = mlx_loaded
    info = runner.info()
    grammars = Grammars.from_json(tokenizer.tokenizer_json(), info.vocab_size, info.eos_token_ids)
    return grammars, tokenizer.wrapped, info.vocab_size


def _qwen3_write(constraint: Constraint, wrapped: Any, vocab: int, text: str) -> None:
    for token in wrapped.encode(text, add_special_tokens=False):
        assert mask_allows(constraint.allowed(), token), wrapped.decode([token])
        constraint.accept(token)


@pytest.mark.mlx
def test_required_allows_calls_of_any_offered_tool_then_the_end(
    qwen3: tuple[Grammars, Any, int],
) -> None:
    grammars, wrapped, vocab = qwen3
    constraint = grammars.compile(ToolCalls({"get_weather": WEATHER, "get_time": TIME}))
    (open_tag,) = wrapped.encode("<tool_call>", add_special_tokens=False)
    assert _allowed(constraint, vocab) == [open_tag]
    _qwen3_write(
        constraint,
        wrapped,
        vocab,
        '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Paris"}}\n</tool_call>\n'
        '<tool_call>\n{"name": "get_time", "arguments": {"zone": "CET"}}\n</tool_call>',
    )
    end = min(wrapped.eos_token_ids)
    assert end in _allowed(constraint, vocab)


@pytest.mark.mlx
def test_a_named_tool_allows_one_call_of_that_tool(qwen3: tuple[Grammars, Any, int]) -> None:
    grammars, wrapped, vocab = qwen3
    tools = {"get_weather": WEATHER, "get_time": TIME}
    constraint = grammars.compile(ToolCalls(tools, only="get_time"))
    _qwen3_write(
        constraint,
        wrapped,
        vocab,
        '<tool_call>\n{"name": "get_time", "arguments": {"zone": "CET"}}\n</tool_call>',
    )
    assert set(_allowed(constraint, vocab)) <= set(wrapped.eos_token_ids)
    other = grammars.compile(ToolCalls(tools, only="get_time"))
    wrong = wrapped.encode('<tool_call>\n{"name": "get_weather"', add_special_tokens=False)
    with pytest.raises(ConstraintFailed):
        _accept_all(other, wrong)


class _CountingMatcher:
    """What _Matched reads of an LLMatcher, counting the masks it computes."""

    def __init__(self) -> None:
        self.masks = 0

    def compute_bitmask(self) -> bytes:
        self.masks += 1
        return bytes([self.masks]) + bytes(7)

    def is_error(self) -> bool:
        return False

    def get_error(self) -> str:
        return ""

    def consume_token(self, sampled_token: int) -> bool:
        return True


def test_the_first_mask_is_computed_at_compile_off_the_engine_thread() -> None:
    """A large schema's first mask can take tens of milliseconds (0049, As built)."""
    from ullm.server.grammar import _Matched

    matcher = _CountingMatcher()
    constraint = _Matched(matcher, 4)
    assert matcher.masks == 1
    assert constraint.allowed() == bytes([1, 0, 0, 0])
    assert matcher.masks == 1
    constraint.accept(5)
    assert constraint.allowed() == bytes([2, 0, 0, 0])
