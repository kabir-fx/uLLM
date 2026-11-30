"""Q5 and Q6: the committed datasets load, and a changed copy is refused (decisions 0036,
0045)."""

import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from evals import data
from jsonschema import Draft202012Validator


def test_gsm8k_has_the_first_200_test_items_in_order() -> None:
    items = data.gsm8k()
    assert [item.index for item in items] == list(range(200))
    assert items[0].question.startswith("Janet\u2019s ducks lay 16 eggs per day.")
    assert items[0].gold == 18
    assert len({item.question for item in items}) == 200


def test_wikitext_is_the_raw_test_text() -> None:
    text = data.wikitext()
    assert text.startswith(" \n = Robert Boulter = \n")
    assert len(text.encode()) == 1_290_590


@pytest.mark.parametrize(
    ("name", "load"),
    [
        ("gsm8k/test-200.jsonl", data.gsm8k),
        ("wikitext-2/wiki.test.raw", data.wikitext),
        ("bfcl/BFCL_v4_simple_python.json", data.bfcl),
        ("bfcl/BFCL_v4_multiple.json", data.bfcl),
    ],
)
def test_a_copy_with_a_changed_byte_is_refused(
    name: str, load: Callable[[], object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutil.copytree(data.DATASETS, tmp_path, dirs_exist_ok=True)
    copy = tmp_path / name
    with copy.open("ab") as f:
        f.write(b" ")
    monkeypatch.setattr(data, "DATASETS", tmp_path)
    with pytest.raises(data.DataChanged, match=name):
        load()


def test_bfcl_has_simple_python_then_multiple_in_file_order() -> None:
    items = data.bfcl()
    ids = [item.id for item in items]
    assert ids == [f"simple_python_{i}" for i in range(400)] + [f"multiple_{i}" for i in range(200)]
    first = items[0]
    assert first.messages == (
        {
            "role": "user",
            "content": "Find the area of a triangle with a base of 10 units and height of 5 units.",
        },
    )
    assert [t["function"]["name"] for t in first.tools] == ["calculate_triangle_area"]
    assert {len(item.tools) for item in items[400:]} == {2, 3, 4}


def test_bfcl_tools_are_openai_tools_the_server_accepts() -> None:
    name = re.compile(r"[A-Za-z0-9_-]{1,64}")
    for item in data.bfcl():
        names = [t["function"]["name"] for t in item.tools]
        assert len(set(names)) == len(names), item.id
        for tool in item.tools:
            assert tool["type"] == "function"
            assert name.fullmatch(tool["function"]["name"]), item.id
            Draft202012Validator.check_schema(tool["function"]["parameters"])


def test_a_tool_is_converted_as_bfcl_converts_it_for_openai_endpoints() -> None:
    function = {
        "name": "geo.distance.find",
        "description": "d",
        "parameters": {
            "type": "dict",
            "properties": {
                "points": {"type": "tuple", "items": {"type": "float"}, "description": "p"},
                "scale": {"type": "float", "description": "Scale."},
                "options": {
                    "type": "dict",
                    "properties": {"fast": {"type": "bool"}, "label": {"description": "l"}},
                },
                "rows": {
                    "type": "array",
                    "items": {"type": "dict", "properties": {"n": {"type": "long"}}},
                },
                "grid": {"type": "list", "items": {"type": "list", "items": {"type": "any"}}},
                "odd": {"type": "Thing"},
            },
            "required": ["points"],
        },
    }

    assert data.openai_tool(function) == {
        "type": "function",
        "function": {
            "name": "geo_distance_find",
            "description": "d",
            "parameters": {
                "type": "object",
                "properties": {
                    "points": {"type": "array", "items": {"type": "number"}, "description": "p"},
                    "scale": {
                        "type": "number",
                        "format": "float",
                        "description": "Scale. This is a float type value.",
                    },
                    "options": {
                        "type": "object",
                        "properties": {
                            "fast": {"type": "boolean"},
                            "label": {"description": "l", "type": "string"},
                        },
                    },
                    "rows": {
                        "type": "array",
                        "items": {"type": "object", "properties": {"n": {"type": "integer"}}},
                    },
                    "grid": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "string"}},
                    },
                    "odd": {"type": "string"},
                },
                "required": ["points"],
            },
        },
    }
    assert function["name"] == "geo.distance.find", "the source is not changed"
