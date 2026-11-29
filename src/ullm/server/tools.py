"""A2: Qwen3's ``<tool_call>`` blocks, read from the reply text in the pieces the engine sends
(decision 0044). Pure Python: it runs on the event loop, never on the engine thread."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from pydantic_core import from_json

OPEN: Final = "<tool_call>"
CLOSE: Final = "</tool_call>"

ToolSpecs = Mapping[str, frozenset[str]]  # declared name -> the names in parameters.required

Failure = Literal["invalid_json", "unknown_tool", "missing_argument", "unclosed"]
ToolOutcome = Literal["ok", Failure]


@dataclass(frozen=True, slots=True)
class ToolCall:
    name: str
    arguments: str  # json.dumps of the object the model wrote


@dataclass(frozen=True, slots=True)
class Malformed:
    text: str  # the block exactly as the model wrote it, tags included
    reason: Failure


Piece = str | ToolCall | Malformed  # str is content text


class ToolCallParser:
    """For any text, every split of it into ``feed`` calls gives the same pieces once adjacent
    content is joined. Whitespace that ends the content so far is held until more content
    follows it; at ``end`` it is dropped if a call was made, so a reply of calls alone has no
    content."""

    def __init__(self, tools: ToolSpecs) -> None:
        self._tools = tools
        self._held = ""  # from OPEN on while in a block, else a tail that could start OPEN
        self._in_block = False
        self._scanned = 0  # in a block, CLOSE cannot start before this index of _held
        self._space = ""  # whitespace that ends the content so far, not yet released
        self._called = False
        self._ended = False

    @property
    def called(self) -> bool:
        return self._called

    def feed(self, text: str) -> list[Piece]:
        if self._ended:
            raise ValueError("feed after end")
        self._held += text
        out: list[Piece] = []
        while True:
            if self._in_block:
                close = self._held.find(CLOSE, self._scanned)
                if close < 0:
                    self._scanned = max(len(OPEN), len(self._held) - len(CLOSE) + 1)
                    return out
                end = close + len(CLOSE)
                block, self._held = self._held[:end], self._held[end:]
                self._in_block = False
                self._block(block, out)
            else:
                start = self._held.find(OPEN)
                if start < 0:
                    keep = _open_prefix(self._held)
                    self._content(self._held[: len(self._held) - keep], out)
                    self._held = self._held[len(self._held) - keep :]
                    return out
                self._content(self._held[:start], out)
                self._held = self._held[start:]
                self._in_block = True
                self._scanned = len(OPEN)

    def end(self) -> list[Piece]:
        self._ended = True
        out: list[Piece] = []
        if self._in_block:
            self._release(Malformed(self._held, "unclosed"), out)
        else:
            self._content(self._held, out)
        self._held = ""
        if not self._called and self._space:
            out.append(self._space)
        self._space = ""
        return out

    def _content(self, text: str, out: list[Piece]) -> None:
        kept = text.rstrip()
        if kept:
            self._release(kept, out)
        self._space += text[len(kept) :]

    def _release(self, piece: str | Malformed, out: list[Piece]) -> None:
        if self._space:
            out.append(self._space)
            self._space = ""
        out.append(piece)

    def _block(self, block: str, out: list[Piece]) -> None:
        checked = _check(block[len(OPEN) : -len(CLOSE)], self._tools)
        if isinstance(checked, ToolCall):
            self._called = True
            out.append(checked)
        else:
            self._release(Malformed(block, checked), out)


def _open_prefix(text: str) -> int:
    """The length of the longest tail of ``text`` that is a proper prefix of OPEN."""
    for n in range(min(len(text), len(OPEN) - 1), 0, -1):
        if text.endswith(OPEN[:n]):
            return n
    return 0


def json_object(text: str) -> dict[str, object] | None:
    """The JSON object ``text`` spells, or None. pydantic-core's parser stops at 200 levels of
    nesting, so the object can be dumped again and rendered by a chat template; NaN and
    Infinity, written or from an overflowing number, are not JSON."""
    try:
        value = from_json(text)
        json.dumps(value, allow_nan=False)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _check(inner: str, tools: ToolSpecs) -> ToolCall | Failure:
    call = json_object(inner)
    if call is None:
        return "invalid_json"
    name = call.get("name")
    if not isinstance(name, str) or name not in tools:
        return "unknown_tool"
    arguments = call.get("arguments", {})
    if not isinstance(arguments, dict):
        return "invalid_json"
    if not tools[name] <= arguments.keys():
        return "missing_argument"
    return ToolCall(name, json.dumps(arguments))
