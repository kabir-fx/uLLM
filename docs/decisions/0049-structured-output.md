# 0049: Structured output: llguidance masks, the request owns its constraint, the mask rides in the plan

**Status:** accepted · **Task:** M6-T3 (A3, Q6)

## Context

- A3: `response_format` with `json_object` or a JSON schema, enforced by an existing constrained-decoding library used as a logits processor in the sampler path, with per-row constraint state in a batch. Check candidate libraries against the pinned MLX and record the choice. Unlocks `tool_choice: "required"` and named tools. Proof: valid-against-schema rate on an eval set, and the measured throughput cost.
- Q6: structured output is scored as the share valid against the schema.
- Decision 0044: tools are parsed from the reply text by `ToolCallParser` on the server. `required`, a named tool and `strict: true` are 400 "until A3". `response_format` other than `{"type": "text"}` is 400 through `_UNSUPPORTED_UNLESS`.
- C3 (`runner/base.py`, v4): the core decides which rows run and which tokens they take; the runner samples. `SamplingParams` reaches the runner once, at `add`. A preempted request is released and added again; its sampled tokens stay on the `Request` and are prefilled again (0038).
- Rules 1, 2, 3, 5 and 10: unconstrained greedy output must not change; only the engine thread touches MLX and KV; `ullm.core` never imports `mlx`; nothing may block the engine thread.

Measured with a throwaway venv (Python 3.12, `mlx==0.32.4`, `transformers==5.23.0`, `tokenizers==0.23.3`) and the pinned Qwen3-0.6B tokenizer (scripts in the session scratchpad, not committed):

| Library | Installs beside pinned MLX | Fits | Result |
|---|---|---|---|
| llguidance 1.9.1 | yes, no runtime dependencies; abi3 wheels for macOS arm64 and manylinux x86_64 | JSON schema, Lark grammars, token references such as `<tool_call>` | chosen |
| outlines-core 0.2.14 | yes | regex and JSON schema only; no token references | `{"type": "object"}` took 3.92 s to index, per request |
| xgrammar 0.2.9 | pulls `torch==2.15.0` | | rejected for the dependency |

llguidance on the Qwen3 vocabulary (151,936 logits; llguidance's bitmask is 18,996 bytes, C3's 18,992, see As built):

- Building the `LLTokenizer` from the Hugging Face tokenizer takes 1.8 s, once at startup.
- Compiling a grammar takes 0.2 to 3.1 ms for the schemas tried, 36.6 ms for a 20,000-value `enum`.
- One mask takes 17 to 20 µs at p50 and 38 to 120 µs at p99 over 19 to 49 tokens. The first mask of a grammar took up to 2.6 ms.
- `<tool_call>` (151657) and `</tool_call>` (151658) can be named in a Lark rule as `<tool_call>`. A terminal cannot hold them.
- When the grammar accepts, the mask allows EOS (151645).
- `whitespace_flexible: false` with `", "` and `": "` separators rejects `{\n`.
- An unimplemented keyword (`dependentSchemas`) and 60 nested `anyOf` levels give an error state at compile, not an exception. A 60-level `$ref` chain with two branches each compiles at once (refs are lazy).
- `LLMatcher` never raises for grammar errors, limits, or a disallowed token: it enters an error state (`is_error`, `get_error`). It drops the GIL while it compiles.

## Usage

```python
# JSON schema
POST /v1/chat/completions {"model": m, "messages": [...],
  "response_format": {"type": "json_schema", "json_schema": {"name": "person",
      "schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}}}
-> choices[0].message.content == '{"name": "Ada"}', finish_reason "stop"

# any JSON object
"response_format": {"type": "json_object"}            -> content is one JSON object

# a call is required; any offered tool
"tools": [...], "tool_choice": "required"              -> tool_calls (one or more), finish_reason "tool_calls"

# this tool, once
"tool_choice": {"type": "function", "function": {"name": "get_weather"}}
                                                       -> exactly one get_weather call

# refused, 400
"response_format": {"type": "json_schema", "json_schema": {"name": "x", "schema": {"dependentSchemas": {...}}}}
    -> invalid_value, param "response_format", llguidance's message
"tool_choice": {"type": "function", "function": {"name": "nope"}}  -> invalid_value, param "tool_choice"
"response_format": json_object or json_schema with tools offered    -> unsupported_value (Q2)
```

```python
# the server, in the chat handler, after render
spec = req.grammar  # GrammarSpec | None, pure data
constraint = (
    None if spec is None else await to_thread(grammars.compile, spec)
)  # GrammarError -> 400
stream = running().submit(prompt, sampling, ..., constraint=constraint)

# the engine thread, inside Request.append, after the stop check
self._constraint.accept(token)  # ConstraintFailed -> the engine ends the request "error"
self._mask = self._constraint.allowed()

# the scheduler, building a plan: reads, never computes
DecodePlan(seqs=..., token_ids=..., blocks=..., masks=tuple(r.mask for r in rows))

# the runner's sampler: the mask first, then temperature, top_p, top_k as today
```

## Shape

**C3 v5** (`runner/base.py`, MLX-free):

```python
Mask = bytes  # bit i % 8 of byte i // 8 allows token i; 4 * ceil(vocab_size / 32) bytes


class Constraint(Protocol):
    """One request's grammar state. The engine thread owns it from submit on."""

    def allowed(self) -> Mask: ...  # the tokens the grammar allows next
    def accept(self, token: int) -> None: ...  # raises ConstraintFailed


class ConstraintFailed(Exception): ...


PrefillPlan.mask: Mask | None = None  # None unless sample is true
DecodePlan.masks: tuple[Mask | None, ...] = ()  # () or one per seq, in seq order
```

New runner invariant 6: a sampled row with a mask returns a token the mask allows. A mask of the wrong length, a mask with no allowed id below `vocab_size`, `masks` of the wrong length, or a mask on a `sample=False` prefill raises `ValueError` before any forward pass (the ledger's checks, invariant 2).

**Core** (`ullm.core`, no llguidance import):

- `Submit.constraint: Constraint | None = None`. The API thread never touches it after `put`; `Submit` stays frozen, the object inside it is handed over.
- `Request` holds the constraint and its next `mask`. `_arrive` computes the first mask; `append` accepts each sampled token, then computes the next mask unless the request finished. All constraint calls are in these two places.
- A `ConstraintFailed` ends the request with `Failed("error")` and `req.aborted{reason="error"}`, as a failed step does.
- Preemption needs nothing: the constraint has accepted exactly the request's `_output`, which the next admission prefills. The rebuilt prefill samples with the mask the request already holds.
- `Scheduler` copies `req.mask` into plans. It computes nothing.

**Runner** (`runner/sampler.py`, `mlx_runner.py`, `fake_runner.py`):

- `SampleRow.mask: mx.array | None`. `_one` applies `mx.where(allowed, logits, -inf)` before anything else, so greedy takes the argmax of allowed tokens and top-p and top-k see only allowed tokens. A row without a mask runs the same graph as today (rule 1).
- The MLX runner unpacks the bytes to a `[vocab]` bool array with MLX shifts. It does not use `llguidance.mlx` (that needs numpy arrays and a custom kernel, and keeps llguidance out of the runner).
- `FakeRunner` keeps its hashed token when the mask allows it, else takes the next allowed id upward, wrapping. So `ullm sim` and core tests can drive constraints without a model.

**Server** (`server/schemas.py`, new `server/grammar.py`):

- `ChatCompletionRequest` accepts `response_format` as `text | json_object | json_schema{name, description?, schema?, strict?}`, and `tool_choice` as `none | auto | required | {type: function, function: {name}}`. A named tool must be offered. `response_format` leaves `_UNSUPPORTED_UNLESS`.
- `req.grammar -> GrammarSpec | None`, pure data:
  - `JsonSchema(schema)`: `json_object` is `{"type": "object"}`.
  - `ToolCalls(tools: Mapping[str, schema], only: str | None)`. `required` is one or more blocks of any offered tool, `only` is exactly one block of that tool. Each block is `<tool_call>\n{"name": "<name>", "arguments": <the tool's parameters schema>}\n</tool_call>`, blocks joined by `\n`, as the Qwen3 template writes them (0044).
- `Grammars` (one per server, built in `cli.py` from the loaded tokenizer) has one entry point, `compile(spec) -> Constraint`. It raises `GrammarError(message)` when the matcher is in an error state after construction. Its JSON options are fixed: `whitespace_flexible: false`, `item_separator: ", "`, `key_separator: ": "`, which is `json.dumps` style. The handler runs `compile` with `anyio.to_thread.run_sync`, so a slow grammar does not block the event loop.
- The adapter wraps `LLMatcher`. `allowed` returns `compute_bitmask()` and raises `ConstraintFailed` if the matcher is in an error state. `accept` calls `consume_token` and raises on `False`.
- The reply path does not change. JSON is content. Required and named calls are text that `ToolCallParser` already turns into `tool_calls`.
- `ullm serve --fake` has no `Grammars`: a request that needs one gets 400 `unsupported_value` ("structured output needs a model"). The fake detokenizer spells tokens as ` t{i}`, so its output could never be JSON.
- `ullm_structured_output_total{kind, outcome}`: `kind` is `json_object | json_schema | tool_required | tool_named`; `outcome` is `ok | refused | failed`. Fixed label values (rule 6).

**Eval and benchmark** (`evals/`, Q6):

- Dataset: JSONSchemaBench (`epfl-dlab/JSONSchemaBench`, MIT by its dataset card, revision `5bd0f4640badc6f3f02df796421d21cb0ca0b141`), 200 schemas: the first 100 test items of `Glaiveai2K` and of `Github_medium`, checked in with the license and attribution. The split sizes are not yet read; the build checks each has 100.
- Prompt: one fixed instruction and the schema as the user message, greedy, `enable_thinking: false`, `max_tokens` 512, one at a time on `--max-num-seqs 1` (as 0036 and 0047). The build takes the instruction from the benchmark's own repository if it has one and records the source, else writes one and records that. Never tuned on the set.
- Each quantization runs the set twice: with `response_format: json_schema` and with `text`. Each reply is labelled `valid`, `invalid` (parses, fails `jsonschema`), `not_json`, `truncated` (`length`) or `refused` (400). The score is `valid` over all 200, and `refused` is reported apart.
- The BFCL set of 0047 runs again with `tool_choice: "required"` and is scored by `evals.tool_calls.outcome`.
- Throughput cost: the 200 schemas at `--max-num-seqs 8` with 8 concurrent clients, constrained and with `text`, bf16; output tok/s and TPOT p50 and p99, committed under `bench/results/m6/`.

What it does not do: speculative or jump-forward decoding (`compute_ff_tokens`), overlap of mask work with the forward pass, `strict` under `tool_choice: "auto"` (Q3), JSON alongside free tool calls (Q2), `reasoning_content`.

## Failure and operation

- **Runs twice:** a constraint belongs to one request. A retried HTTP request compiles a new one.
- **Crashes halfway:** a bug in the core aborts every live request, as today. A `ConstraintFailed` ends one request with `error` and leaves the batch running.
- **Two writers:** the API thread builds the matcher and hands it over in `Submit`. Only the engine thread calls it afterwards (rule 2). No lock.
- **Hostile input:** a schema arrives within the body limit of 0044. Compile runs off the event loop and off the engine thread, under llguidance's default `LLParserLimits`, and an error becomes a 400. Per-step work on the engine thread is bounded by `step_lexer_fuel` (200,000, about 14 ms per row by llguidance's own figure) and `step_max_items` (50,000). The build measures a worst-case mask on hostile schemas and lowers these limits if a step costs more than 1 ms per row (Q5).
- **The model never closes the JSON:** `max_tokens` ends it with `length`, as OpenAI does. Fixed separators remove the whitespace loop a flexible grammar allows.
- **A user stop string matches inside the JSON:** the reply ends early and is not valid. That is the client's request.
- **Seen in production:** `ullm_structured_output_total`, `req.aborted{reason="error"}` in the trace, the eval scores, and the throughput run.

## Trade-offs accepted

- We accept serial mask work on the engine thread (about 20 µs per constrained row per step, measured at p50) in exchange for one owner of constraint state and no change to preemption. Overlap with the GPU would need the runner to own the constraint.
- We accept 19 KB of mask bytes per constrained row in each plan in exchange for a runner that knows nothing about grammars.
- We accept that JSON output has one spelling (`json.dumps` style) in exchange for no whitespace loops.
- We accept llguidance as a dependency on every platform, because the server imports it and the core job runs server tests on Linux.

## Alternatives considered

- **The runner owns the constraint** (`add(seq, sampling, constraint)`, mask and advance inside `execute`): it could overlap mask work with the forward pass, but a preempted sequence is added again and must get a constraint that already accepted its output. So the core keeps it and the runner borrows it, and constraint failures need a new channel in `StepResult`. Two owners, more interface, for about 0.3 ms per 16-row step.
- **The core computes masks in the scheduler:** a failure would surface inside `schedule`, where an exception is a core bug. `Request.append` is the one place a token arrives.
- **outlines-core:** no token references for `<tool_call>`, and 3.92 s to index `{"type": "object"}`.
- **xgrammar:** needs torch.
- **Check and resample** (no mask): unbounded retries, and greedy would repeat the same wrong token.

## Questions the author settled

The author approved the design as recommended: no `<think>` block, 400 for JSON with tools under `auto`, `strict` only where enforced, a failed grammar ends the reply, and step limits lowered only if a measured step passed 1 ms (it did not, see As built).

1. With thinking on, may the model write a `<think>` block before the JSON? Recommended: no. The grammar starts at the first token, so `content` always parses.
2. `response_format` JSON with tools offered under `auto`: refuse, or allow "JSON or calls"? Recommended: refuse with 400 for now.
3. `strict: true` on a tool: accept it when `tool_choice` is `required` or named, where the schema is enforced, and keep the 400 under `auto`? Recommended: yes.
4. A grammar failure in the middle of a reply: end the request with an error, or continue without the constraint? Recommended: end it.
5. If a hostile schema makes one mask cost more than 1 ms, lower `step_lexer_fuel` and `step_max_items` so the request fails instead? Recommended: yes.

## As built

- **Mask length.** C3 keeps `4 * ceil(vocab_size / 32)` bytes (18,992 for Qwen3). llguidance 1.9.1 returns `vocab_size // 32 + 1` words (18,996 bytes); the adapter cuts the last word, whose bits name no token.
- **First mask.** `Engine._arrive` calls `Request.constrain()` after the request is live and queued, so a `ConstraintFailed` there ends it with `Failed("error")` before the runner sees it.
- **A finished request** accepts nothing: `Request.append` advances the constraint and takes the next mask only when the token did not finish the reply. A reply cut by `max_tokens` or a stop string cannot turn into an error.
- **Plans without constraints are unchanged:** `DecodePlan.masks` is `()` unless a row has a mask, and the sampler builds today's graph for a row without one. `make equivalence` passes (21 tests), and `make bench-smoke` gives 60.0 output tok/s and TPOT p50 15.5 ms against the base's 59.9 and 15.7.
- **MLX reads the mask** with `mx.array(memoryview(mask))`: MLX 0.32.4 accepts any buffer, though its stub lists only DLPack objects.
- **`Grammars.from_json`** builds the `LLTokenizer` from `MLXTokenizer.tokenizer_json()`, the Hugging Face `tokenizer.json`, so llguidance stays out of the runner. Tests without a model build one from a 256-byte vocabulary through llguidance's `TokenizerWrapper`, with `<tool_call>` and `</tool_call>` added as special tokens, so the server tests run real grammars on `FakeRunner`.
- **Q5, measured** on Qwen3's tokenizer with default limits, 60 random allowed tokens per walk, 3 walks each: a 20,000-value `enum`, 500 optional properties, 40 nested `anyOf` levels, a backtracking `pattern`, a 2,000-branch `pattern`, an array of 50-property `anyOf` objects. No step after the first passed 0.53 ms. The first mask in a process took 0.76 to 1.37 ms once; later grammars' first masks took 0.03 to 0.04 ms. So the limits stay at llguidance's defaults. 40 nested `anyOf` levels are refused at compile ("recursion limit exceeded"); 500 optional properties compile and then fail mid-reply on `max_items_in_row` (2,000), which ends the reply with an error (question 4).
- **An overlapping `oneOf` is refused** with a 400 (disjoint branches compile): llguidance does not implement `oneOf` whose branches can both match unless `coerce_one_of` treats it as `anyOf`, which can accept JSON that matches two branches. Refusing keeps "valid" exact. The server pins every JSON option, `coerce_one_of` and `lenient` included, and drops a client's own `x-guidance`, so a client cannot loosen them.
- **Each tool's `parameters` is its own JSON root** in the tool-call grammar, with the call's fixed text (`{"name": "<tool>", "arguments": ` and `}`) as Lark literals around it, so `$ref`s such as the `#/$defs/...` that `openai.pydantic_function_tool` writes resolve against the tool's schema.
- **The first mask is computed in `Grammars.compile`,** on the worker thread, and handed to the engine with the constraint. A review found that a 10,000-property schema's first mask took 134 ms on the engine thread and stalled every stream for up to 285 ms; with the first mask moved, the longest gap of a plain stream beside four such requests is 49.5 ms (median 6.4 ms both), and such a schema then fails on its first accept in 1.9 ms.
- **Eval prompt:** JSONSchemaBench's own system message, `core/messages.py` of `epfl-dlab/jsonschemabench` at `8003e84`, with none of its worked examples (its code adds two by default), then the schema. One more count beside the labels: free replies that are one ```` ```json ```` fence around valid JSON (`valid_in_fence`). They are not scored valid.
- **On the real model,** greedy Qwen3-0.6B repeats inside an unbounded array until `max_tokens`; forced to call on "Hello!", it calls `get_weather` for city after city until `max_tokens`; and with thinking on, `json_object` gets its reasoning as one long string. Each reply matches the grammar.
- **Results** (claims 62 and 63): constrained, 171, 171 and 165 of 200 schemas valid for bf16, 8-bit and 4-bit, none invalid, 20 refused (7 for `oneOf`, 6 for an unknown `format`, 5 for unimplemented keywords such as `dependencies`, 2 for `minProperties` or `maxProperties` with free keys), the rest cut off at 512 tokens; free, none parses, 130 to 138 are fenced valid JSON. BFCL with `required`, 599 of 600 for each. Paired cost: an 8-row decode step with every row masked is 24.24 ms at p50 against 23.41 ms (+3.5%); the grammar costs 29 µs per token at p50 and 242 µs at p99 on the engine thread. Three tokens of ordinary schemas take 1.0 to 1.4 ms, every run. The author kept the default limits: question 5's bound was for hostile schemas, and lowering the limits would end those three valid replies with an error. The 8-client run (179.1 against 173.8 output tok/s) is not a paired comparison: constrained replies are shorter and 20 are refused.

## First step

A failing test that a `DecodePlan` row with a one-token mask samples that token on `FakeRunner` and on `MLXRunner`, at temperature 0 and 1.
