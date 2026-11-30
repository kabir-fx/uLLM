"""A2: the tool-call parser gives the same pieces however the engine splits the reply text,
and never raises on model text (decision 0044)."""

import itertools
import re

from hypothesis import example, given
from hypothesis import strategies as st

from ullm.server.tools import Malformed, Piece, ToolCall, ToolCallParser

TOOLS = {"f": frozenset({"x"}), "g": frozenset()}

# Fragments that build tags, JSON and near-misses of both, so blocks open, close and break.
fragments = st.sampled_from(
    [
        "<tool_call>",
        "</tool_call>",
        "<tool",
        "_call>",
        "</tool",
        "<",
        ">",
        '{"name": "f", "arguments": {"x": 1}}',
        '{"name": "g"}',
        '{"name": "h", "arguments": {}}',
        '{"name": "f", "arguments": {}}',
        '{"name": "f", "arguments": "x"}',
        "[1]",
        "NaN",
        "{",
        "\n",
        " ",
        "a",
        "é",
    ]
)
texts = st.lists(fragments, max_size=12).map("".join)


def _merged(pieces: list[Piece]) -> list[Piece]:
    """Adjacent content joined and empty content dropped: what a split may change."""
    out: list[Piece] = []
    for piece in pieces:
        if isinstance(piece, str):
            if not piece:
                continue
            if out and isinstance(out[-1], str):
                out[-1] += piece
                continue
        out.append(piece)
    return out


def _parse(chunks: list[str]) -> list[Piece]:
    parser = ToolCallParser(TOOLS)
    pieces = [piece for chunk in chunks for piece in parser.feed(chunk)]
    return pieces + parser.end()


@st.composite
def splits(draw: st.DrawFn) -> tuple[str, list[str]]:
    text = draw(texts)
    cuts = sorted(draw(st.sets(st.integers(0, len(text)), max_size=8)))
    bounds = [0, *cuts, len(text)]
    return text, [text[a:b] for a, b in itertools.pairwise(bounds)]


@given(splits())
@example(
    ('a\n<tool_call>{"name": "g"}</tool_call>', ["a", '\n<tool_call>{"name": "g"}</tool_call>'])
)
def test_the_pieces_are_the_same_for_every_split(case: tuple[str, list[str]]) -> None:
    text, chunks = case
    assert _merged(_parse(chunks)) == _merged(_parse([text]))


@given(texts)
@example('a \n<tool_call>{"name": "g"}</tool_call>\n b\n')
def test_one_character_at_a_time_gives_the_same_pieces(text: str) -> None:
    assert _merged(_parse(list(text))) == _merged(_parse([text]))


@given(st.lists(st.text(max_size=20), max_size=8))
def test_the_parser_never_raises_on_any_text(chunks: list[str]) -> None:
    _parse(chunks)


@given(splits())
def test_each_closed_block_is_one_call_or_one_broken_block(case: tuple[str, list[str]]) -> None:
    text, chunks = case
    pieces = _parse(chunks)
    blocks = BLOCK.findall(text)
    if pieces and isinstance(pieces[-1], Malformed) and pieces[-1].reason == "unclosed":
        pieces = pieces[:-1]
    closed = [p for p in pieces if isinstance(p, ToolCall | Malformed)]
    assert len(closed) == len(blocks)
    for piece, block in zip(closed, blocks, strict=True):
        if isinstance(piece, Malformed):
            assert piece.text == block


@given(splits())
def test_with_no_call_the_content_is_the_text(case: tuple[str, list[str]]) -> None:
    text, chunks = case
    pieces = _parse(chunks)
    content = [p if isinstance(p, str) else p.text for p in pieces if not isinstance(p, ToolCall)]
    if len(content) == len(pieces):
        assert "".join(content) == text


BLOCK = re.compile(r"<tool_call>.*?</tool_call>", re.DOTALL)
