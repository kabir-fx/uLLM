"""Keep the conversation of a `claude -p --output-format stream-json` session and render it
as Markdown (decision 0052). The stream also carries the account's rate limits, credential
expiry and local paths, so only messages and a short result survive.

    uv run python scripts/render_mcp_session.py <raw.jsonl> <prompt> <out dir>
"""

import json
import sys
from pathlib import Path
from typing import Any

RESULT_FIELDS = ("num_turns", "duration_ms", "is_error")


def conversation(lines: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for line in lines:
        event = json.loads(line)
        if event["type"] in ("assistant", "user"):
            content = event["message"]["content"]
            if isinstance(content, list):
                content = [b for b in content if b.get("type") != "thinking"]
            out.append({"type": event["type"], "content": content})
        elif event["type"] == "result":
            out.append({"type": "result", **{k: event.get(k) for k in RESULT_FIELDS}})
    return out


def _result_text(block: dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content or [])


def render(events: list[dict[str, Any]], prompt: str) -> str:
    out = ["# Claude Code uses `ullm mcp`", "", "## Prompt", "", prompt, ""]
    for event in events:
        if event["type"] == "assistant":
            for block in event["content"]:
                if block["type"] == "text" and block["text"].strip():
                    out += ["## Claude", "", block["text"].strip(), ""]
                elif block["type"] == "tool_use":
                    args = json.dumps(block["input"], indent=2)
                    out += [f"### Tool call: `{block['name']}`", "", "```json", args, "```", ""]
        elif event["type"] == "user" and isinstance(event["content"], list):
            for block in event["content"]:
                if block.get("type") == "tool_result":
                    error = " (error)" if block.get("is_error") else ""
                    out += [f"### Tool result{error}", "", "```json"]
                    out += [_result_text(block).strip(), "```", ""]
        elif event["type"] == "result":
            out += ["## Session", ""]
            out += [f"- {k}: {event[k]}" for k in RESULT_FIELDS] + [""]
    return "\n".join(out)


if __name__ == "__main__":
    raw, prompt, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    events = conversation(raw.read_text().splitlines())
    (out / "session.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    (out / "transcript.md").write_text(render(events, prompt))
