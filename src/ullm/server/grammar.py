"""A3: structured output's grammars, compiled by llguidance (decision 0048).

``Grammars.compile`` runs on a worker thread. The ``Constraint`` it returns is
handed to the engine in ``Submit``, and from then on only the engine thread
calls it (rule 2).
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

from llguidance import LLMatcher, LLParserLimits, LLTokenizer

from ullm.runner.base import Constraint, ConstraintFailed, Mask, mask_bytes
from ullm.server.tools import CLOSE, OPEN

if TYPE_CHECKING:
    from llguidance._lib import JsonCompileOptions  # only in the type stub

# json.dumps's spelling. Free whitespace lets a small model loop on it.
JSON_OPTIONS: Final["JsonCompileOptions"] = {
    "whitespace_flexible": False,
    "item_separator": ", ",
    "key_separator": ": ",
}


StructuredKind = Literal["json_object", "json_schema", "tool_required", "tool_named"]
StructuredOutcome = Literal["ok", "refused", "failed"]


@dataclass(frozen=True, slots=True)
class JsonSchema:
    schema: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCalls:
    """One or more ``<tool_call>`` blocks of the offered tools, or exactly one of ``only``,
    each as the Qwen3 template writes them (0044)."""

    tools: Mapping[str, Mapping[str, Any]]  # name -> its parameters schema
    only: str | None = None


GrammarSpec = JsonSchema | ToolCalls


@dataclass(frozen=True, slots=True)
class Structured:
    """What a request asked to enforce, and how the metric names it."""

    kind: StructuredKind
    spec: GrammarSpec


class GrammarError(Exception):
    """llguidance cannot compile the grammar: the client's request is at fault."""


class Grammars:
    """One per server, for the served model's tokenizer."""

    def __init__(self, tokenizer: LLTokenizer, limits: LLParserLimits | None = None) -> None:
        self._tokenizer = tokenizer
        self._limits = limits or LLParserLimits(verbose_errors=False)

    @classmethod
    def from_json(cls, tokenizer_json: str, vocab_size: int, eos: frozenset[int]) -> "Grammars":
        """From a Hugging Face ``tokenizer.json``, with masks as wide as the logits. About
        0.4 s for Qwen3, so once at startup."""
        return cls(LLTokenizer(tokenizer_json, n_vocab=vocab_size, eos_token=sorted(eos)))

    def compile(self, spec: GrammarSpec) -> Constraint:
        try:
            grammar = _grammar(spec)
        except ValueError as e:  # llguidance refuses a schema that is not a JSON object
            raise GrammarError(str(e)) from None
        matcher = LLMatcher(self._tokenizer, grammar, log_level=0, limits=self._limits)
        if matcher.is_error():
            raise GrammarError(matcher.get_error())
        return _Matched(matcher, mask_bytes(self._tokenizer.vocab_size))


def _grammar(spec: GrammarSpec) -> str:
    match spec:
        case JsonSchema(schema=schema):
            return LLMatcher.grammar_from_json_schema(dict(schema), overrides=JSON_OPTIONS)
        case ToolCalls(tools=tools, only=only):
            names = [only] if only is not None else list(tools)
            body = {
                "anyOf": [_call(name, tools[name]) for name in names],
                "x-guidance": JSON_OPTIONS,
            }
            calls = "call" if only is not None else 'call ("\\n" call)*'
            return LLMatcher.grammar_from_lark(
                f"start: {calls}\n"
                f'call: {OPEN} "\\n" body "\\n" {CLOSE}\n'
                f"body: %json {json.dumps(body)}\n"
            )


def _call(name: str, parameters: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"name": {"const": name}, "arguments": dict(parameters)},
        "required": ["name", "arguments"],
        "additionalProperties": False,
    }


class _Matched:
    """``LLMatcher`` never raises for a grammar error; it enters an error state for good."""

    def __init__(self, matcher: LLMatcher, size: int) -> None:
        self._matcher = matcher
        self._size = size

    def allowed(self) -> Mask:
        mask = self._matcher.compute_bitmask()
        if self._matcher.is_error():
            raise ConstraintFailed(self._matcher.get_error())
        # llguidance 1.9.1 sizes it vocab // 32 + 1 words; the bits past C3's name no token.
        return mask[: self._size]

    def accept(self, token: int) -> None:
        if not self._matcher.consume_token(token):
            raise ConstraintFailed(self._matcher.get_error())
