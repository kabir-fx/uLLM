# M6-T3: Structured output and its eval

**State:** built, with verdicts in. See Result.
**Decision record:** [0048](../decisions/0048-structured-output.md) (the full design, for agents) · **Spec:** roadmap A3, Q6, task M6-T3

## The goal

A client can ask for a reply that is valid JSON, or valid against a JSON schema. A client can also make the model call a tool, or call one named tool.

## The problem

- Today the server refuses `response_format` JSON, `tool_choice: "required"`, a named tool, and `strict` (decision 0044).
- A small model often writes JSON that breaks the schema. M6-T2 measured 2 to 4 malformed calls and 2 to 3 calls off the schema in 600 items.
- The only sure fix is to stop the model from sampling a bad token. So a mask must reach the sampler on the engine thread.
- Output with no constraint must stay exactly as it is now (rule 1).
- `ullm.core` must not import `mlx`, and nothing may block the engine thread (rules 3 and 5).
- A preempted request must go on with the same constraint state (decision 0038).

## How it works

```
 client                 server (event loop)                engine thread (core)        runner
 POST {response_format} req.grammar -> GrammarSpec
                        Grammars.compile (worker thread)
                          -> Constraint (llguidance) ----> Submit.constraint
                                                           Request: mask = allowed()
                                                           Scheduler: plan.masks  ---> sampler: logits where mask
                                                           Request.append(token) <--- token
                                                             accept(token), next mask
 JSON content     <---- _Reply (no change)        <------- Delta / Finished
```

1. `ChatCompletionRequest`, in `src/ullm/server/schemas.py`, accepts `response_format` and the two new `tool_choice` forms. It gives `req.grammar`, plain data that names the grammar.
2. `Grammars`, in the new `src/ullm/server/grammar.py`, compiles that data with llguidance. A schema that llguidance cannot compile gets a 400.
3. `Constraint`, in `src/ullm/runner/base.py`, is the seam. The engine sees only `allowed()` and `accept(token)`.
4. `Request`, in `src/ullm/core/request.py`, owns the constraint. It accepts each sampled token and keeps the next mask.
5. `Scheduler` copies each mask into the plan. `PrefillPlan.mask` and `DecodePlan.masks` are new fields in C3.
6. The sampler, in `src/ullm/runner/sampler.py`, removes every token the mask forbids before temperature, `top_p` and `top_k`.
7. `FakeRunner` obeys masks, so core tests and `ullm sim` run without a model.

The agent measured these facts in a throwaway environment with the pinned MLX and the Qwen3 tokenizer:

- llguidance installs with no other package. xgrammar needs torch. outlines-core took 3.92 s to prepare `{"type": "object"}`.
- One llguidance mask takes about 20 µs at p50. The first mask of a grammar took up to 2.6 ms.
- A grammar compiles in 0.2 to 3.1 ms, and a 20,000-value `enum` in 36.6 ms.
- llguidance can name `<tool_call>` as one token. So a grammar can force the Qwen3 call format.
- A bad schema puts llguidance in an error state. It does not raise.

## What you get at the end

- `ullm serve`, then the OpenAI SDK with `response_format={"type": "json_schema", ...}`, gives JSON that the schema accepts.
- `tool_choice="required"` and a named tool give `tool_calls` from the real model.
- Tests show that a one-token mask forces that token on `FakeRunner` and `MLXRunner`, greedy and sampled.
- The equivalence tests show that output with no constraint does not change.
- A core test preempts a constrained request and shows that the reply still matches the grammar.
- API tests cover each new 400 reply.
- An eval on 200 JSONSchemaBench schemas, for bf16, 8-bit and 4-bit, with and without the constraint. The README table gets the scores.
- The BFCL set from M6-T2 runs again with `tool_choice: "required"`.
- A throughput run at 8 concurrent clients gives the cost of the constraint in output tok/s and TPOT.
- `ullm_structured_output_total{kind, outcome}` on `/metrics`.

What you do not get yet:

- Jump-forward decoding, which writes forced tokens without a forward pass. No task plans it.
- JSON together with free tool calls (question 2).
- A separate `reasoning_content` field for thinking text.

## Where this puts the project

```
M5  █ █ ░ ░ ░ ░
M6  █ █ ▓ ░ ░
M7  ░ ░ ░ ░ ░
```

This slice opens the structured-output rows of gate G6 ("evals committed"). M6-T4 (record mode) and M6-T5 (the MCP server) do not need it. Section 0 lists `/gate M3` as the next Lane A step. This design does not change that order.

## What you approve

Choices you can disagree with:

- **llguidance** beat outlines-core and xgrammar. It needs no other package, it is fast, and it can name the `<tool_call>` token.
- **The request owns the constraint, and the mask goes in the plan.** This beat a runner that owns the constraint. With the runner as owner, a preempted request needs a constraint that the core keeps. So two parts own one state. The runner design could hide the mask work behind the GPU. That saves about 0.3 ms in a 16-row step.
- **A new C3 version (v5)** with `Mask`, `Constraint`, `PrefillPlan.mask` and `DecodePlan.masks`.
- **One JSON spelling:** `", "` and `": "` separators, and no free whitespace. A small model can loop on whitespace when the grammar allows it.
- **`--fake` refuses structured output with a 400.** The fake detokenizer writes ` t{i}`, so its text can never be JSON.
- **llguidance is a dependency on every platform.** The server imports it, and the core job tests the server on Linux (rule 12).
- **Decision number 0048.** If Lane B takes 0048 first, this record moves to the next number.

Open questions, each with the agent's recommendation:

1. With thinking on, can the model write a `<think>` block before the JSON? **Recommended: no.** The grammar starts at the first token, so the content always parses.
2. A JSON `response_format` while tools are offered under `auto`: refuse it, or allow "JSON or calls"? **Recommended: refuse with a 400 for now.**
3. Accept `strict: true` on a tool when `tool_choice` is `required` or named? There the schema is enforced. **Recommended: yes, and keep the 400 under `auto`.**
4. The grammar fails in the middle of a reply. End the request with an error, or continue with no constraint? **Recommended: end it.**
5. A hostile schema makes one mask cost more than 1 ms. Lower llguidance's step limits so that the request fails? **Recommended: yes.**

## What can go wrong

- The mask work is serial on the engine thread. Each constrained row adds about 20 µs to each step. The throughput run shows the real cost.
- Each constrained row adds 19 KB of mask bytes to each plan.
- A hostile schema can make one mask slow for every row in the batch. The build measures this and sets the limits (question 5).
- The model can reach `max_tokens` before the JSON closes. The reply then ends with `length`, and the JSON is not complete.
- A client `stop` string can match inside the JSON. The reply then ends early.
- The constraint can change which tokens a quantized model picks. So constrained scores do not show the quality of free output. The eval reports both.

## Words

| Word | Meaning |
|---|---|
| constraint | One request's grammar state. It tells which tokens may come next. |
| mask | One bit per token id. A set bit allows that token in the next step. |
| llguidance | A Rust library with Python bindings that turns a JSON schema or a grammar into masks. |
| JSONSchemaBench | A public set of real JSON schemas for testing constrained decoding. |
| Lark grammar | A text format for grammar rules. llguidance reads it. |

## Learn from this slice

**Who owns state decides the shape.** The constraint must survive preemption. The `Request` already keeps the sampled tokens through preemption. So the constraint lives next to them, and preemption needs no new code.

**A mask does not change the model, only the choice.** The forward pass is the same. The sampler sets forbidden logits to minus infinity, then greedy or sampling works as before. Output with no mask runs the same graph as today, so rule 1 holds.

**Measure the library before you pick it.** The roadmap names no library. A short spike showed that one candidate needs torch and one is too slow on a plain schema. The record keeps those numbers.

Test yourself: a constrained request is preempted after 40 tokens. What does the next admission prefill, and which mask does its first sampled token use?

<details>
<summary>Answer</summary>

It prefills the prompt and the 40 sampled tokens (decision 0038). The constraint already accepted those 40 tokens before the preemption. So the request's stored mask is the correct mask for token 41, and nothing replays.

</details>

## Result

- **State:** built and checked. Proof VERIFIED at `9afa6eb`. Review READY at `83e81cf` after fixes. `make ci` green at `83e81cf`.
- **What a client gets:** `response_format` `json_object` or `json_schema`, and `tool_choice` `required` or a named tool, enforced while the model samples. With the constraint, 171, 171 and 165 of 200 JSONSchemaBench schemas get valid JSON (bf16, 8-bit, 4-bit). None gets invalid JSON. 20 schemas get a 400, because llguidance cannot compile them. The rest stop at 512 tokens. Without it, none of the 200 replies parses: the model wraps its JSON in a markdown fence.
- **Tool calls:** BFCL with `required` is valid in 599 of 600 for each quantization, against 564, 566 and 430 free.
- **What it costs:** a masked 8-row decode step takes 24.24 ms at p50. With no masks it takes 23.41 ms. The grammar costs 29 µs per token on the engine thread at p50, and 242 µs at p99. Unconstrained replies do not change: `make equivalence` passes, and `make bench-smoke` gives 60.0 output tok/s against 59.9 before.
- **What changed from the design:** each tool's `parameters` is its own JSON root, so `$ref` works. The first mask is computed at compile, off the engine thread. A client's `x-guidance` is dropped. You kept llguidance's default limits.
- **Still open, your call:** a grammar that fails mid-reply returns 503 with `Retry-After`, the same as a failed step. `ok` also counts replies cut at `max_tokens`.
