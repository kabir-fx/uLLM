"""Render a `claude -p --output-format stream-json` session as Markdown (decision 0052).

uv run python scripts/render_mcp_session.py <session.jsonl> <prompt> > transcript.md
"""

import json
import sys
from pathlib import Path
from typing import Any


def _result_text(block: dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content or [])


def render(lines: list[str], prompt: str) -> str:
    out = ["# Claude Code uses `ullm mcp`", "", "## Prompt", "", prompt, ""]
    for line in lines:
        event = json.loads(line)
        match event.get("type"):
            case "assistant":
                for block in event["message"]["content"]:
                    if block["type"] == "text" and block["text"].strip():
                        out += ["## Claude", "", block["text"].strip(), ""]
                    elif block["type"] == "tool_use":
                        args = json.dumps(block["input"], indent=2)
                        out += [f"### Tool call: `{block['name']}`", "", "```json", args, "```", ""]
            case "user":
                for block in event["message"]["content"]:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        error = " (error)" if block.get("is_error") else ""
                        out += [f"### Tool result{error}", "", "```json"]
                        out += [_result_text(block).strip(), "```", ""]
            case "result":
                out += [
                    "## Session",
                    "",
                    f"- turns: {event.get('num_turns')}",
                    f"- duration: {event.get('duration_ms')} ms",
                    f"- error: {event.get('is_error')}",
                    "",
                ]
    return "\n".join(out)


if __name__ == "__main__":
    session, prompt = Path(sys.argv[1]), sys.argv[2]
    sys.stdout.write(render(session.read_text().splitlines(), prompt))
