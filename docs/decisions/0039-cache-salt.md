# 0039: Cache salt: the salt seeds the prefix-key chain, and a script measures the side channel it closes

**Status:** accepted · **Task:** M3-T7 (E12)

## Context

- Decision 0037: `prefix_keys(tokens, block_size)` chains `h_i = blake2b(h_{i-1} || tokens_i, digest_size=16)` from `h_{-1}` of sixteen zero bytes. It names M3-T7 to seed `h_{-1}` from the salt. Its trust boundary says `cached_tokens` in each reply tells a client, to 16 tokens and with no noise, whether another request sent the same prefix, and that E12's demonstration should read both channels.
- Decision 0038: `cache_held(seq, tokens)` keys every full block of a preempted sequence, decode blocks included, and a resumed prefill's `cache_prompt` keys its context. So generated tokens become keys. It says M3-T7's salt must cover these keys too.
- `BlockManager` computes keys in three places: `allocate_prompt`, `prompt_fits` and `cache_held`. `cache_prompt` registers the keys `allocate_prompt` kept on the table. The `Scheduler` is the only caller of all four.
- `Submit` carries `tenant` (DEC-9, set from M8). Decision 0010 left the salt off the ticket until E12 had a reader. Telemetry carries `tenant` on `req.arrived`. Nothing else names a tenant.
- C1 lists `cache_salt` as a later field. `ChatCompletionRequest` keeps unknown fields in `ignored_fields` and logs their names, so today a client's `cache_salt` is ignored and blocks are shared.
- vLLM has the same field: a non-empty string, mixed into the first block's hash only. With chained keys, the first block's hash reaches every later key.

## Usage

```python
# the API
POST /v1/chat/completions {"model": ..., "messages": [...], "cache_salt": "tenant-a"}
# cache_salt: a string of 1 to 256 characters, or absent or null for the unsalted namespace
# "", 257 characters or a non-string -> 400 invalid_value, param cache_salt

# the server
running().submit(prompt, sampling, max_tokens=..., stop=req.stop, trace=..., cache_salt=req.cache_salt)

# the scheduler: every key the manager makes for a sequence comes from the salt its table holds
self._blocks.prompt_fits(req.context, share, spare, salt=req.cache_salt)
cached = self._blocks.allocate_prompt(req.seq, req.context, share=share, salt=req.cache_salt)
self._blocks.cache_held(victim.seq, victim.context[: victim.kv_tokens])   # the table's salt

# the keys
prefix_keys(tokens, 16, salt=None)        # unchanged from 0037: the root is 16 zero bytes
prefix_keys(tokens, 16, salt="tenant-a")  # root = blake2b("tenant-a", digest_size=16, person=b"ullm-cache-salt")
# no key of one salt equals a key of another or of None, short of a blake2b collision

# the demonstration, against a running real-model server with the cache on
uv run python -m scripts.side_channel --port 8000 --out bench/results/m3/side-channel
```

## Shape

1. **The root.** `prefix_keys(tokens, block_size, *, salt: str | None)`. The salt is keyword-only and has no default, so every caller must say which namespace it means. `None` keeps 0037's zero root, so unsalted keys and every existing test stay as they are. A string gives `blake2b(salt.encode(), digest_size=16, person=b"ullm-cache-salt")`. The personalisation separates the root from the chain's own digests.
2. **The table holds the salt.** `allocate_prompt(seq, prompt, share, *, salt)` stores the salt on the sequence's `_Table`. `cache_held(seq, tokens)` keys with the table's salt and takes none of its own. So a sequence cannot register a key in another namespace than the one it looked up in. `cache_prompt` is unchanged: it registers the keys `allocate_prompt` kept. `prompt_fits(prompt, share, spare, *, salt)` needs it to count hits.
3. **The ticket.** `Submit.cache_salt: str | None = None`, checked in `__post_init__` as `None` or a `str` of 1 to `MAX_CACHE_SALT` (256) characters that encodes to UTF-8. `Request.cache_salt` reads it. `EngineClient.submit(..., cache_salt=None)`. The `Scheduler` passes it at its three call sites.
4. **The API.** `ChatCompletionRequest.cache_salt: str | None = Field(default=None, min_length=1, max_length=MAX_CACHE_SALT)`, the one constant in `ullm.core.engine`. The server passes it to `submit`. The cap is there because `prompt_fits` hashes the salt again on every step its request waits at the head of the queue. Without it, a salt near the body cap (about 6 MB on the default model) cost 4.4 ms a call, against 0.002 ms at 256 characters, and each waiting request kept it in memory. JSON cannot carry an unencodable string, so the UTF-8 check guards only in-process callers of `EngineClient.submit`, whose bad salt would otherwise raise on the engine thread.
5. **Kept secret.** The salt goes in no telemetry event, log line, metric, or reply. C2 and C3 do not change. The runner never sees keys.
6. **The demonstration.** `scripts/side_channel.py` drives a running server. Each trial makes a fresh random secret prefix of `n` tokens. The victim sends the secret plus its own question. In exactly half of the trials, in random order, the attacker then sends the secret, otherwise a fresh random prefix of the same length, plus its own question. The attacker streams with `max_tokens` 1 and records TTFT (time to the first chunk with text or a finish reason) and `cached_tokens`. Its TTFT threshold is calibrated from its own probes first: a fresh prefix sent twice gives one miss and one hit. It guesses "the victim sent it" when TTFT is under the midpoint of the two medians, and separately when `cached_tokens > 0`. Three conditions: no salt for either, different salts, the same salt. Prefix lengths 32, 256 and 1,024 tokens, 40 trials each, seed 0. The script writes `raw.jsonl` (one line per probe), `env.json` from `bench.conditions.environment`, and `summary.md`: accuracy of each guess per condition and length, with a Wilson 95% interval.
7. **Decode keys.** The salt covers them by construction (point 2). An engine test on `FakeRunner` proves it: a victim with salt A is preempted, so its decode blocks are Cached, then a probe of its whole context gets 0 cached tokens with salt B and with no salt, and hits with salt A.

What this does not do: derive the salt from an API key (M8), add a per-tenant pool or quota, isolate anything but the prefix cache (preemption pressure is still shared), or change `cached_tokens` reporting.

## Failure and operation

- **Twice.** The same salt gives the same keys, so a tenant's repeated prompts hit as in 0037.
- **A raise halfway.** Unchanged from 0037 and 0038: `allocate_prompt` changes nothing when it raises `OutOfBlocks`.
- **Concurrent writers.** None: the engine thread owns the manager (rule 2). The salt is immutable on the ticket.
- **Trust boundary.** The salt comes from the client and is the client's word until M8. A client that knows another tenant's salt shares its namespace. So before M8 the salt isolates cooperating clients, and M8 makes it a property of the API key. A salt of 256 characters adds no measurable cost: `prefix_keys` of a 40-token prompt took 0.002 ms with and without it. An empty string is refused, so `""` cannot mean a namespace different from "absent" by accident.
- **In production.** `cached_tokens` and the hit counter fall when tenants salt traffic that used to share a system prompt. That is the cost, not a fault. `summary.md` shows the cost in its same-salt and different-salt rows.

## Results

`bench/results/m3/side-channel/`, Apple M4, AC, Qwen3-0.6B bf16, commit `7fed3d0`, 40 trials per cell, one request at a time, without B5's run conditions (no `powermetrics`, other apps open): the TTFT figures show the channel, not a benchmark. With no salt the attacker was right in 40 of 40 trials at 32, 256 and 1,024 tokens, from TTFT and from `cached_tokens` alike. At 32 tokens the median TTFT was 32.6 ms when the victim sent the secret and 37.3 ms when it did not, and the threshold still separated every trial on an idle server. With different salts every probe reported `cached_tokens` 0, and both guesses were right in 20 of 40, the trials where the secret was not sent. Half the trials are positive by construction, so 20 of 40 is what an attacker gets that always guesses "not sent": chance. With the same salt, 40 of 40, so a tenant keeps its own hits. Claims 48 and 49.

## Trade-offs accepted

- We accept that unsalted requests share one namespace, in exchange for keeping M3-T5's behaviour, every benchmark group and vLLM's meaning of the field.
- We accept no sharing across salts, even for a common system prompt. A public shared prefix would need its own namespace, which nobody has asked for.
- We accept that the script runs sequential requests on an idle server, so it measures the channel at its clearest. Under load the TTFT channel is noisier. The `cached_tokens` channel is not.

## Alternatives considered

- **Key the table by `(salt, key)` and keep unsalted chains.** The manager's index then knows salts, and `cache_held` still needs the salt. It lost because it adds state for the same isolation the root gives.
- **One block pool per salt.** It isolates memory pressure too. It lost because a pool sized per tenant wastes the pool, and E12 asks only to stop sharing.
- **Mix the salt into the first block only, as vLLM does.** Equal in effect with chained keys. It lost only because E10 and 0037 name the root.
- **Hide `cached_tokens` from replies.** It closes one channel and leaves TTFT, and the field is part of C1.
