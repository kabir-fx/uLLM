"""A2: the tool-call parser on good and broken samples of Qwen3's format (decision 0044)."""

import json

import pytest

from ullm.server.tools import Failure, Malformed, Piece, ToolCall, ToolCallParser

WEATHER = {"get_weather": frozenset({"city"}), "now": frozenset()}


def _parse(*chunks: str) -> list[Piece]:
    """The pieces, adjacent content joined."""
    parser = ToolCallParser(WEATHER)
    out: list[Piece] = []
    for piece in [p for chunk in chunks for p in parser.feed(chunk)] + parser.end():
        if isinstance(piece, str) and out and isinstance(out[-1], str):
            out[-1] += piece
        else:
            out.append(piece)
    return out


def test_a_call_becomes_one_tool_call_with_arguments_as_a_json_string() -> None:
    text = '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Paris"}}\n</tool_call>'
    [call] = _parse(text)
    assert call == ToolCall("get_weather", json.dumps({"city": "Paris"}))


def test_two_calls_become_two_tool_calls_and_whitespace_around_them_is_dropped() -> None:
    one = '<tool_call>\n{"name": "now"}\n</tool_call>'
    two = '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Oslo"}}\n</tool_call>'
    assert _parse("\n", one, "\n", two, "\n") == [
        ToolCall("now", "{}"),
        ToolCall("get_weather", '{"city": "Oslo"}'),
    ]


def test_text_before_and_after_a_call_stays_content_in_order() -> None:
    call = '<tool_call>{"name": "now"}</tool_call>'
    assert _parse("Let me check.\n", call, "\nDone.") == [
        "Let me check.",
        ToolCall("now", "{}"),
        "\n\nDone.",
    ]


def test_a_tag_split_across_pieces_is_held_until_it_completes() -> None:
    parser = ToolCallParser(WEATHER)
    assert parser.feed("hi <to") == ["hi"]
    assert parser.feed('ol_call>{"name": "now"}</tool') == []
    assert parser.feed("_call>") == [ToolCall("now", "{}")]


def test_text_that_only_looks_like_the_start_of_a_tag_is_released() -> None:
    parser = ToolCallParser(WEATHER)
    assert parser.feed("a <tool") == ["a"]
    assert parser.feed("box>") == [" ", "<toolbox>"]


@pytest.mark.parametrize(
    ("inner", "reason"),
    [
        ('{"name": "now"', "invalid_json"),
        ("[1, 2]", "invalid_json"),
        ('{"name": "now", "arguments": NaN}', "invalid_json"),
        ('{"name": "now", "arguments": {"x": NaN}}', "invalid_json"),
        ('{"name": "now", "arguments": {"x": 1e400}}', "invalid_json"),
        ('{"name": "now", "arguments": {"x": -1e400}}', "invalid_json"),
        ('{"name": "now", "arguments": ' + '{"a": ' * 300 + "1" + "}" * 301, "invalid_json"),
        ('{"name": "now", "arguments": "{}"}', "invalid_json"),
        ('{"arguments": {}}', "unknown_tool"),
        ('{"name": 3}', "unknown_tool"),
        ('{"name": "delete_everything", "arguments": {}}', "unknown_tool"),
        ('{"name": "get_weather", "arguments": {"town": "Paris"}}', "missing_argument"),
        ('{"name": "get_weather"}', "missing_argument"),
    ],
)
def test_a_broken_block_becomes_content_exactly_as_written(inner: str, reason: Failure) -> None:
    block = f"<tool_call>\n{inner}\n</tool_call>"
    assert _parse("x", block) == ["x", Malformed(block, reason)]


def test_a_block_that_never_closes_is_returned_at_the_end_as_unclosed() -> None:
    parser = ToolCallParser(WEATHER)
    assert parser.feed('ok <tool_call>{"name": "now"') == ["ok"]
    assert parser.end() == [" ", Malformed('<tool_call>{"name": "now"', "unclosed")]


def test_held_text_that_could_start_a_tag_is_released_at_the_end() -> None:
    parser = ToolCallParser(WEATHER)
    assert parser.feed("so <tool_ca") == ["so"]
    assert parser.end() == [" ", "<tool_ca"]


def test_whitespace_with_no_call_is_kept_exactly() -> None:
    assert "".join(map(str, _parse("\n\n", " "))) == "\n\n "


def test_a_broken_block_counts_as_no_call_so_whitespace_is_kept() -> None:
    parser = ToolCallParser(WEATHER)
    pieces = parser.feed("\n<tool_call>{</tool_call>") + parser.end()
    assert not parser.called
    assert pieces == ["\n", Malformed("<tool_call>{</tool_call>", "invalid_json")]


def test_called_reports_a_valid_call_only() -> None:
    parser = ToolCallParser(WEATHER)
    parser.feed('<tool_call>{"name": "nope"}</tool_call>')
    assert not parser.called
    parser.feed('<tool_call>{"name": "now"}</tool_call>')
    assert parser.called


def test_deeply_nested_json_is_a_broken_block_not_a_crash() -> None:
    inner = "[" * 100_000 + "]" * 100_000
    [piece] = _parse(f"<tool_call>{inner}</tool_call>")
    assert isinstance(piece, Malformed)
    assert piece.reason == "invalid_json"


def test_feed_after_end_is_a_server_bug() -> None:
    parser = ToolCallParser(WEATHER)
    parser.end()
    with pytest.raises(ValueError, match="after end"):
        parser.feed("x")
