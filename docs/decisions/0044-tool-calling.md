# 0044: Tool calling: the server parses `<tool_call>` blocks from the reply text; the engine does not change

**Status:** accepted · **Task:** M6-T1 (A2)

## Context

- A2: accept `tools` and `tool_choice` (`auto` default, `none` ignores tools, `required` and a named tool are 400 until A3). The template writes the tools into the prompt. The model emits `<tool_call>{"name": ..., "arguments": {...}}</tool_call>`. The parser turns blocks into OpenAI `tool_calls` with `function.arguments` as a JSON string, sets `finish_reason: "tool_calls"`, holds a block back while streaming and sends one `tool_calls` event at its close. Malformed output never crashes: it becomes ordinary content, and the failure is counted.
- Decision 0009: the core's `FinishReason` is `"stop" | "length"`. The server's own `FinishReason` gains `"tool_calls"`, which the server, not the engine, decides.
- Decision 0003 and `ullm.telemetry.events.ReqFinished.reason` already allow `"tool_calls"`. Nothing emits it. `Metrics` pre-creates `ullm_requests_total{finish_reason="tool_calls"}`, which every committed `metrics.txt` shows as 0.
- `ChatCompletionRequest` (`server/schemas.py`) rejects `tools` other than `[]`, `tool_choice` other than `none`/`auto`, and `role: "tool"`. `TEMPLATE_KWARGS` keeps `tools` out of `chat_template_kwargs` on purpose, so it cannot bypass field checks. `FIXED_TEMPLATE_OPTIONS` (`runner/mlx_runner.py`) names `tools` and `documents` as the template inputs it leaves open.
- `Tokenizer.render(messages, template_kwargs)` is the only way a prompt is made. `TemplateMessage` is `{role: system|user|assistant, content: str}`. Callers: `server/app.py`, `bench/make_workload_{a,bc}.py`, `scripts/{kv_layouts,step_costs}.py`, tests.
- The engine streams `Delta(text)` then `Finished(text, reason, ...)` or `Failed`. Text reaching the server has already passed the stop check: a stop string is cut, and text that could start one is held back.

Measured on the pinned Qwen3-0.6B tokenizer (`transformers` 5.23.0, `apply_chat_template(..., sanitize_control_tokens=True)`), with a throwaway script:

- `<tool_call>` is token 151657 and `</tool_call>` is 151658. Both are added tokens with `special=False`. `ByteDetokenizer` spells an added token as its content, so the server sees the literal tag text.
- A user or tool message containing `<tool_call>` renders it as text, not as token 151657. `<|im_end|>` inside a tool's `description`, a tool's `name`, a call's `arguments` (as a dict or a string), or a tool message's `content` renders as text: the count of token 151645 does not change.
- An assistant message with `tool_calls` and no `content` key fails the template (`UndefinedError`). With `content: ""` it renders `<tool_call>\n{"name": "f", "arguments": {...}}\n</tool_call>`.
- With tools, the template opens a system turn listing each tool as `tool | tojson` inside `<tools></tools>`. A `tool` message renders inside a `user` turn as `<tool_response>\n...\n</tool_response>`.

## Usage

```python
# the API, round 1
POST /v1/chat/completions {"model": m, "messages": [{"role": "user", "content": "Weather in Paris?"}],
  "tools": [{"type": "function", "function": {"name": "get_weather",
             "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]}
-> choices[0] = {"message": {"role": "assistant", "content": null,
                 "tool_calls": [{"id": "call_r1-7_0", "type": "function",
                                 "function": {"name": "get_weather", "arguments": "{\"city\": \"Paris\"}"}}]},
                 "finish_reason": "tool_calls"}

# round 2: the client ran the tool and resends the whole history
"messages": [user, {"role": "assistant", "content": null, "tool_calls": [...as returned...]},
             {"role": "tool", "tool_call_id": "call_r1-7_0", "content": "{\"temp_c\": 18}"}]
-> an ordinary reply, finish_reason "stop"; usage.prompt_tokens_details.cached_tokens covers round 1's prompt blocks

# streaming: content deltas as today; a block is held back, then one event at its close
data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_r1-7_0", "type": "function",
       "function": {"name": "get_weather", "arguments": "{\"city\": \"Paris\"}"}}]}}]}
data: {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}

# refused, 400
"tool_choice": "required" | {"type": "function", ...}  -> unsupported_value, param tool_choice (needs A3)
"tool_choice" without "tools"                          -> invalid_value, param tool_choice
"parallel_tool_calls": false                           -> unsupported_parameter
"function": {"strict": true, ...}                      -> unsupported_value (needs A3)
two tools with one name, a name outside [A-Za-z0-9_-]{1,64}, more than 128 tools -> invalid_value, param tools
a call's "arguments" that is not a JSON object        -> invalid_value, param messages
```

```python
# the server, inside _Reply, the same for both reply modes
parser = ToolCallParser(req.tool_specs)  # None when no tools or tool_choice "none": today's path
for piece in parser.feed(delta.text):
    ...  # str | ToolCall | Malformed
for piece in parser.end():
    ...  # at Finished: flushes held text; an open block is Malformed
```

## Shape

`src/ullm/server/tools.py`, pure Python, no MLX, no I/O:

```python
ToolSpecs = Mapping[str, frozenset[str]]  # declared name -> the names in parameters.required


@dataclass(frozen=True, slots=True)
class ToolCall:
    name: str
    arguments: str  # json.dumps of the object the model wrote


Failure = Literal["invalid_json", "unknown_tool", "missing_argument", "unclosed"]


@dataclass(frozen=True, slots=True)
class Malformed:
    text: str  # the block exactly as the model wrote it, tags included
    reason: Failure


Piece = str | ToolCall | Malformed  # str is content text


class ToolCallParser:
    def __init__(self, tools: ToolSpecs) -> None: ...
    def feed(self, text: str) -> list[Piece]: ...
    def end(self) -> list[Piece]: ...
    @property
    def called(self) -> bool: ...  # at least one ToolCall so far
```

Rules the parser keeps, for any text and any split of it into `feed` calls:

1. **Split invariance.** The pieces it returns, joined in order, are the same for every split. A property test drives it with Hypothesis, like `StopCheck`'s.
2. **Blocks.** A block runs from `<tool_call>` to the first `</tool_call>` after it. Text that could be the start of `<tool_call>` (up to 10 characters at the end) is held back until it cannot. Inside a block nothing is released until the close.
3. **Validation.** The text inside the tags, stripped, must be a JSON object with a string `name` in `tools`, an object `arguments` (absent means `{}`), and every name in that tool's `required` among the keys of `arguments`. `NaN` and `Infinity`, written or from an overflowing number such as `1e400`, are not JSON, nesting past 200 levels is refused, and `arguments` that is not an object is `invalid_json`. `json_object` in `tools.py` does this parse, with pydantic-core's depth-bounded parser, for the model's text and for the `arguments` a client sends back, so the two sides accept the same calls. Nothing more of the JSON Schema is checked; Q6 (M6-T2) measures the rest. The first rule broken names the `Failure`.
4. **Trailing whitespace.** The whitespace that ends the content so far is held, character by character, until more content or a broken block follows it. At `end`, held whitespace is dropped if `called`, else released. So a reply that is only calls has `content: null`, a reply with no calls keeps today's content exactly, and the whitespace between text and a call is dropped.
5. **Never raises** on any model text. `feed` after `end` raises `ValueError` (a server bug, not model output).

`server/schemas.py`:

- `FunctionDef {name, description?, parameters: dict = {}, strict?}`, `ToolDef {type: "function", function}`. `tools: tuple[ToolDef, ...]`, at most `MAX_TOOLS = 128`, unique names. `tool_choice: Literal["none", "auto"] | None`.
- Messages become a union on `role`: system or developer, user, assistant (`content` may be null when `tool_calls` is non-empty; `tool_calls[].function.arguments` must parse to a JSON object), tool (`tool_call_id`, `content`). Each has `template() -> TemplateMessage`. An assistant message with null content gives `content: ""`. An error's `param` leaves out the role pydantic adds for the union, so it reads `messages.0.content` as before.
- `ChatCompletionRequest.tool_specs -> ToolSpecs | None` and `template_tools -> list[dict]` (each `ToolDef` dumped without `strict` and without nulls). Both are empty when `tool_choice` is `"none"`.
- `tools` and `tool_choice` leave `_UNSUPPORTED_UNLESS`. `parallel_tool_calls` joins it, allowed `(True,)`.
- Replies: `FinishReason = Literal["stop", "length", "tool_calls"]`. `AssistantMessage.tool_calls`, `Delta.tool_calls` carry `{index (deltas only), id, type: "function", function: {name, arguments}}`. `id` is `call_<rid>_<n>`. `AssistantMessage.tool_calls` is left out when empty, so a reply with no calls is byte for byte today's.

`runner/base.py`:

- `TemplateMessage` gains `role: "tool"` and `tool_calls: NotRequired[list[TemplateToolCall]]`, where `TemplateToolCall = {type: "function", function: {name: str, arguments: dict[str, object]}}` (Hugging Face's shape, so a template other than Qwen3's reads it too).
- `Tokenizer.render(messages, template_kwargs, *, tools)`: keyword-only, no default, as 0039 did for `salt`, so every caller says what it sends. `MLXTokenizer` passes `tools=list(tools) or None`. With `tools=()` the prompt is today's, token for token (a test holds it). `FakeTokenizer` spells a non-empty list as one `"tools\n<json>\n"` line first, and an assistant message's calls as JSON after its content.

`server/app.py`: `_Reply` takes the parser (or `None`) and a `count: Callable[[ToolOutcome], None]`. `finish_reason` is `"tool_calls"` when `parser.called` and the engine's reason is `"stop"`; otherwise the engine's reason. Non-streaming joins `str` and `Malformed.text` into `content`. Streaming sends each `str` and `Malformed.text` as a content delta and each `ToolCall` as one `tool_calls` delta, in order.

`telemetry/metrics.py`: `Metrics.tool_call(outcome)` on `ullm_tool_calls_total{outcome}`, outcome `ok` or a `Failure`, five values pre-created. The server calls it on the event loop thread, so the one-thread rule of 0024 holds. It is the first metric not read from a C2 event: the engine never sees tool calls.

What it does not do: run tools, check a `tool_call_id` against earlier calls (the Qwen3 template ignores ids), parse inside the engine, constrain decoding (A3), or treat `<think>` text differently.

## Failure and operation

- **Twice.** One parser per reply, no shared state. Ids are unique per server process because `rid` is.
- **Halfway.** `Failed` mid-block: the held text is dropped and the error event is sent as today. A client that leaves: `_Reply` aborts as today; the parser is garbage.
- **Two writers.** The parser and the counter run on the event loop only. The engine thread does not change.
- **Trust boundaries.** Client side: names are pattern-checked, tool count and duplicates capped, `arguments` parsed by `json_object` (so a deep object cannot overflow the template's `tojson` into a 500), unknown roles refused. The template's sanitizer encodes control-token text in every tool and message string as text (measured above). `tools` count toward the body cap as kept text (0011). Model side: model text is untrusted input to the parser. It never raises, a held block is bounded by `max_tokens`, and a block only becomes a call after validation.
- **Stop strings.** The engine's stop check runs first. A stop string inside a block cuts it, so the block is `unclosed` and returned as content.
- **Seeing it.** `ullm_tool_calls_total{outcome}` on `/metrics`. Tool-call validity per quantization is M6-T2's eval (Q6).

## Trade-offs accepted

- We accept the tags as text, not token ids, in exchange for no engine or C3 change. A model could spell `<tool_call>` from ordinary tokens. Then it still parses, which matches the template's own text.
- We accept that a streaming client sees nothing while a block is open, in exchange for never sending a half call. OpenAI streams argument fragments. A2 asks for one event per call.
- We accept that a malformed block reaches the client with its tags, in exchange for content that is exactly what the model wrote. A2's "raw tags never reach the client" holds for every valid call.
- We accept that `<tool_call>` inside a `<think>` block is parsed as a call. Qwen3 places calls after `</think>`. M6-T2 will show whether this happens.
- We accept that `req.finished.reason` in C2 stays the engine's view (`stop`), so the telemetry and the reply can name different reasons for one request. The tool counter is the server's view.
- Rule 1 does not change: with no tools the prompt and the reply path are today's, and tools change only the prompt, not the sampler.

## Alternatives considered

- **Token-level detection in `ullm.core`**, a `StopCheck`-like check on ids 151657 and 151658 from `RunnerInfo`, with a `ToolCall` engine output: lost because it puts JSON parsing on the engine thread (rule 5), adds model-specific ids to C3, and changes the core's `Output` for an API concern that 0009 gave to the server.
- **An async stream adapter**, `with_tool_calls(stream, specs) -> AsyncIterator[...]` wrapping `RequestStream`: lost because it ties the rules to asyncio, so Hypothesis cannot drive them directly. The sync parser is the same logic with a smaller seam. `_Reply`'s loop is the adapter.
- **Parse the whole text at `Finished` for non-streaming, incrementally for streaming**: lost as two ways to do one task. One parser serves both, and the split-invariance property ties them.

## Decided by the author

1. `tool_choice: "none"` drops the tools from the prompt. The prompt equals a request with no tools.
2. C2 keeps `"tool_calls"` in `req.finished.reason`. It is documented as unused: the engine reports its own reason (`stop` or `length`), and the reply's `finish_reason` is the server's. `ullm_requests_total{finish_reason="tool_calls"}` stays 0; `ullm_tool_calls_total{outcome}` counts calls. No contract change.
3. A malformed block reaches the client verbatim, tags included.
4. The SDK round trip runs twice: on a scripted runner in `tests/` in CI, streaming and not, and once on the real model in `make test`, which records round 2's `cached_tokens` as a new row in `docs/CLAIMS.md`. `make test` runs no model (`-m "not mlx"`), so the real round trip is marked `mlx` and runs in `make test-mlx` and the CI `mlx` job: `tests/integration/test_tool_round_trip.py`, claim 60.

## First step

The parser's property test (split invariance, never raises) and the sample tests on good and broken blocks, against the `ToolCallParser` sketch.
