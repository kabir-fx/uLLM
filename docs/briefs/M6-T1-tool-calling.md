# M6-T1: Tool calling

**State:** DONE at `63f815a`. Type `/ship` to open the pull request.
**Decision record:** [0044](../decisions/0044-tool-calling.md) (the full design, for agents) · **Spec:** roadmap A2, C1, task M6-T1

## The goal

A client can send `tools` with a chat request, and the model can ask to call one. The reply gives the call as OpenAI `tool_calls`. So an agent on the OpenAI SDK works against uLLM with no change.

## The problem

- Today the server refuses `tools`, refuses `role: "tool"` messages, and has no `tool_calls` in a reply.
- Qwen3 writes a call as text: `<tool_call>{"name": ..., "arguments": {...}}</tool_call>`. Something must turn that text into the OpenAI shape.
- The engine must not change for an API feature. Only the engine thread touches MLX, and nothing may slow it (rules 2 and 5).
- Decision 0009 says the server, not the engine, decides `finish_reason: "tool_calls"`.
- Output with no tools must stay exactly as it is now. Rule 1 and every benchmark depend on it.
- A small model writes broken calls. A broken call must never crash a reply (risk R-9).

## How it works

```
 client                       server (event loop)                     engine thread
 POST {tools, messages} ->    ChatCompletionRequest checks tools
                              Tokenizer.render(..., tools=...)  ->    Submit (no change)
                                                                      Delta text ...
 content deltas        <-     ToolCallParser.feed(text)         <-    Delta text ...
 one tool_calls event  <-       holds <tool_call> ... </tool_call>
 finish "tool_calls"   <-     ToolCallParser.end()              <-    Finished "stop"
```

1. `ChatCompletionRequest`, in `src/ullm/server/schemas.py`, accepts `tools` and `tool_choice`. It accepts assistant messages with `tool_calls` and `tool` messages. It refuses `required`, a named tool, and `strict` until A3.
2. `Tokenizer.render`, in `src/ullm/runner/base.py`, takes a new `tools` argument. The real tokenizer gives it to the chat template. With no tools, the prompt is the same as today.
3. `ToolCallParser`, in the new `src/ullm/server/tools.py`, reads the reply text in pieces. It gives content text, valid calls, and broken blocks. The streaming reply and the JSON reply use the same parser.
4. `_Reply`, in `src/ullm/server/app.py`, sends each piece. A valid call becomes one `tool_calls` event. A broken block becomes ordinary content.
5. `Metrics.tool_call`, in `src/ullm/telemetry/metrics.py`, counts each block as `ok` or as one of four failures.

The agent measured these facts on the pinned Qwen3 tokenizer with a throwaway script:

- `<tool_call>` and `</tool_call>` are single tokens, and the detokenizer gives their text. So a text parser sees them.
- The template sanitizer turns control tokens into text in tool names, descriptions, arguments and tool results. So a client cannot close a turn through a tool field.
- An assistant message with calls and no `content` key breaks the template. So the server gives it empty content.

## What you get at the end

- `ullm serve`, then the OpenAI SDK with `tools=[...]`, gives `tool_calls` for the real model.
- A property test shows that the parser gives the same result for every split of the text. It also shows that the parser never raises.
- Sample tests cover good calls, two calls, and text before and after a call. They also cover each failure: broken JSON, an unknown tool, a missing required argument, and a tag that never closes.
- API tests cover each new 400 reply, `tool` messages, and a prompt with no tools that equals today's prompt.
- An SDK round trip with a fake tool runs in CI on a scripted runner, streaming and not.
- `ullm_tool_calls_total{outcome}` on `/metrics`.

What you do not get yet:

- The tool-call eval across three quantizations comes in M6-T2.
- `tool_choice: "required"`, named tools and `strict` come with structured output in M6-T3.
- Workload D, with recorded agent traffic, comes in M6-T4.

## Where this puts the project

```
M0  █ █ █ █ █ █ █ █ █
M1  █ █ █ █ █ █ █ █
M2  █ █ █ █ █ █ █ █ █ █ █ █ ░
M3  █ █ █ █ █ █ █ █ █
M4  █ █ ░
M5  ░ ░ ░ ░ ░ ░
M6  ▓ ░ ░ ░ ░
M7  ░ ░ ░ ░ ░
```

This slice opens M6-T2 (the tool-call eval) and M6-T5 (the MCP server). Section 0 names `/gate M3` as the next Lane A step. This design does not block it, but you can run the gate first.

## What you approve

- **The server parses the text, and the engine does not change.** This beat a token check inside `ullm.core`. That check puts JSON work on the engine thread and adds Qwen3 token ids to the runner contract.
- **One parser for both reply modes.** This beat a parse of the full text for JSON replies. Two parsers can drift. The property test ties the two modes together.
- **A streaming client sees nothing while a call is open.** This beat argument fragments, as OpenAI sends them. A2 asks for one event for each call.
- **The parser checks only the name and the required arguments.** It does not check the rest of the JSON Schema. M6-T2 measures the full schema match.
- **`render` takes `tools` with no default.** Each caller must say what it sends, as with `salt` in decision 0039.

Your answers to the open questions:

1. `tool_choice: "none"` drops the tools from the prompt. The prompt then equals a request with no tools.
2. C2 keeps `"tool_calls"` as a reason of `req.finished`. The decision record says that the engine never sends it. The contract does not change.
3. A broken block reaches the client exactly as the model wrote it, tags included.
4. A scripted runner proves the SDK round trip in CI. One round trip on the real model runs in `make test`. It records the prefix hit of round 2 as a claim.

## What can go wrong

- The small model writes broken calls often. You see a high failure count on `/metrics` and tags in `content`. M6-T2 gives the rate.
- A stop string inside a call cuts it. The client gets the broken block as content.
- The model can write `<tool_call>` inside its `<think>` text. The parser then reads it as a call.
- The telemetry says `stop` for a request whose reply says `tool_calls`. The engine only sees the end token.
- A client that streams sees a pause while the model writes a long call.

## Words

| Word | Meaning |
|---|---|
| tool call | A request from the model that the client runs a named function with given arguments. |
| block | The text from `<tool_call>` to the next `</tool_call>`. |
| broken block | A block that fails a check. The client gets it as ordinary content. |
| split invariance | The parser gives the same result however the engine cuts the text into pieces. |
| scripted runner | A test runner that gives a fixed list of tokens, so a test can make the model "write" a call. |

## Learn from this slice

The engine never runs a tool. The client runs it and sends the result back as a `tool` message. So tool calling is a text format and an API shape, not engine work.

A streaming parser must give the same answer for any split of its input. The stop check in decision 0009 has the same rule. A property test is the cheap way to prove it.

An agent sends the whole history again on each round. The new prompt starts with the old prompt, so the prefix cache serves most of it.

**Test yourself:** why does the parser hold back the end of the text when it reads `<tool`?

<details><summary>Answer</summary>

The next piece can complete `<tool_call>`. If the parser sends `<tool` as content first, the raw tag reaches the client, and the call is lost.

</details>

## Result

**State:** DONE. Proof VERIFIED at `b73860d`. Review READY at `63f815a`, after one re-check of the review fixes. `make ci` passes at `63f815a`.

Against the plan:
- The real model calls `get_weather` with `{"city": "Paris"}`. Round 2 reads 144 of its 199 prompt tokens from the prefix cache (claim 60).
- The real round trip runs under the `mlx` marker, not in `make test`. `make test` runs no model.
- A reply with no tools is the same as on `main`. The verifier compared 48 request shapes, streamed and not.
- Whitespace between text and a call is dropped. The first rule held whitespace only when it came as a piece by itself, so a split changed the reply.

Bugs found and fixed, each with a test that failed first:
- A split changed the reply when a newline came as a piece by itself.
- The number `1e400` from the model became `Infinity` in `arguments`, which is not JSON.
- A client could send deeply nested `arguments` in the history and get a 500 from the chat template.
- One open block cost 5,452 ms for 32,000 pieces on the event loop. It now costs 234 ms.

The review also added tests for `length` after a call and for the last text on the finish event.

`make bench-smoke` gave no change that the run order did not explain. Base then head gave TPOT p50 26.7 and 28.4 ms. Head then base gave 17.5 and 18.9 ms.

Not proven: round 2 while streaming on the real model. Only one prompt ran on the real model.

Read these yourself:
- `src/ullm/server/tools.py`, `ToolCallParser._content` and `feed`: the held whitespace and the tag held at the end.
- `src/ullm/server/app.py`, `_Reply._write_events`: the last text rides on the finish event.
- `src/ullm/server/schemas.py`, `ChatCompletionRequest._consistent`: `tool_choice` with no tools is now a 400.
