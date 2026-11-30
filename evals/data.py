"""The committed eval datasets (Q5 and Q6, decisions 0036 and 0047). Each loads only while
its bytes have the sha256 recorded here, so an edited copy cannot change a score unnoticed. The
sources and licenses are in each folder's README.md."""

import copy
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from evals.score import gold

DATASETS = Path(__file__).parent / "datasets"
GSM8K = "gsm8k/test-200.jsonl"
WIKITEXT = "wikitext-2/wiki.test.raw"
BFCL = ("bfcl/BFCL_v4_simple_python.json", "bfcl/BFCL_v4_multiple.json")
JSONSCHEMABENCH = (
    "jsonschemabench/Glaiveai2K-test-100.jsonl",
    "jsonschemabench/Github_medium-test-100.jsonl",
)
SHA256 = {
    GSM8K: "bd70035c7acaf107b4e0d077c605a23c3d3a0acb4342e5bc60099e6ad9ff4284",
    WIKITEXT: "173c87a53759e0201f33e0ccf978e510c2042d7f2cb78229d9a50d79b9e7dd08",
    BFCL[0]: "82dd63ba502eb2520c6b5d1d9a5c4b590e03ff261565175561f6228a367d1991",
    BFCL[1]: "aef168155ebd74b7ac2401198b201343bc7d16d7a3d7e0d4e6d8ee82c6969b2a",
    JSONSCHEMABENCH[0]: "2c5be81f0169318cc6dad53e4cac3a97f850e4151fe119947f9a41b10c2d6a64",
    JSONSCHEMABENCH[1]: "56701d0cf87e06354ae1ffea5e46431cd5379310b8b4b5a278a49a3a9dbccc0a",
}

# bfcl_eval/constants/type_mappings.py, GORILLA_TO_OPENAPI, at the commit in bfcl/README.md.
_OPENAPI_TYPES = {
    "integer": "integer",
    "number": "number",
    "float": "number",
    "string": "string",
    "boolean": "boolean",
    "bool": "boolean",
    "array": "array",
    "list": "array",
    "dict": "object",
    "object": "object",
    "tuple": "array",
    "any": "string",
    "byte": "integer",
    "short": "integer",
    "long": "integer",
    "double": "number",
    "char": "string",
    "ArrayList": "array",
    "Array": "array",
    "HashMap": "object",
    "Hashtable": "object",
    "Queue": "array",
    "Stack": "array",
    "Any": "string",
    "String": "string",
    "Bigint": "integer",
}


class DataChanged(Exception):
    """A dataset whose bytes differ from the recorded ones."""


@dataclass(frozen=True, slots=True)
class Item:
    index: int  # the line in GSM8K's test.jsonl, from 0
    question: str
    gold: Decimal


@dataclass(frozen=True, slots=True)
class ToolItem:
    id: str  # BFCL's, such as "simple_python_0"
    messages: tuple[Mapping[str, str], ...]
    tools: tuple[dict[str, Any], ...]  # OpenAI tools, as the request's "tools" takes them


@dataclass(frozen=True, slots=True)
class SchemaItem:
    id: str  # JSONSchemaBench's unique_id
    schema: dict[str, Any]


def _read(name: str) -> bytes:
    raw = (DATASETS / name).read_bytes()
    if (digest := hashlib.sha256(raw).hexdigest()) != SHA256[name]:
        raise DataChanged(f"{name}: sha256 {digest}, recorded {SHA256[name]}")
    return raw


def gsm8k() -> tuple[Item, ...]:
    rows = [json.loads(line) for line in _read(GSM8K).decode().splitlines()]
    return tuple(Item(i, row["question"], gold(row["answer"])) for i, row in enumerate(rows))


def wikitext() -> str:
    return _read(WIKITEXT).decode()


def _cast_types(properties: dict[str, Any]) -> dict[str, Any]:
    # bfcl_eval/model_handler/utils.py, _cast_to_openai_type, with GORILLA_TO_OPENAPI: nested
    # types are converted only to the depths BFCL converts them.
    for value in properties.values():
        if "type" not in value:
            value["type"] = "string"
        else:
            if value["type"] == "float":
                value["format"] = "float"
                value["description"] += " This is a float type value."
            value["type"] = _OPENAPI_TYPES.get(value["type"], "string")
        if value["type"] in ("array", "object"):
            if "properties" in value:
                value["properties"] = _cast_types(value["properties"])
            elif "items" in value:
                items = value["items"]
                items["type"] = _OPENAPI_TYPES[items["type"]]
                if items["type"] == "array" and "items" in items:
                    items["items"]["type"] = _OPENAPI_TYPES[items["items"]["type"]]
                elif items["type"] == "object" and "properties" in items:
                    items["properties"] = _cast_types(items["properties"])
    return properties


def openai_tool(function: Mapping[str, Any]) -> dict[str, Any]:
    """One BFCL function as an OpenAI tool, as BFCL's ``convert_to_tool`` makes it for OpenAI
    endpoints: a dot in the name becomes ``_``, and BFCL's types become JSON Schema types."""
    converted = copy.deepcopy(dict(function))
    converted["name"] = re.sub(r"\.", "_", converted["name"])
    converted["parameters"]["type"] = "object"
    converted["parameters"]["properties"] = _cast_types(converted["parameters"]["properties"])
    return {"type": "function", "function": converted}


def bfcl() -> tuple[ToolItem, ...]:
    rows = [json.loads(line) for name in BFCL for line in _read(name).decode().splitlines()]
    return tuple(
        ToolItem(
            row["id"],
            tuple(row["question"][0]),
            tuple(openai_tool(f) for f in row["function"]),
        )
        for row in rows
    )


def jsonschemabench() -> tuple[SchemaItem, ...]:
    rows = [
        json.loads(line) for name in JSONSCHEMABENCH for line in _read(name).decode().splitlines()
    ]
    return tuple(SchemaItem(row["unique_id"], json.loads(row["json_schema"])) for row in rows)
