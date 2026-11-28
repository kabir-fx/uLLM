"""Claim 2: 16 concurrent ~5k+ token chats, max_tokens 300, temperature 0."""

import asyncio
import random
import sys

import httpx2 as httpx

PORT = int(sys.argv[1])
BASE = f"http://127.0.0.1:{PORT}"
WORDS = ("river stone maple copper lantern orbit velvet harbor meadow signal canyon ember "
         "glacier puzzle saddle thunder violet window yonder zephyr anchor basket candle").split()


def prompt(i: int) -> str:
    rng = random.Random(i)
    body = " ".join(rng.choice(WORDS) for _ in range(rng.randint(4600, 5400)))
    return f"Request {i}. Here is a list of words:\n{body}\n\nWrite a long story using these words."


async def one(client: httpx.AsyncClient, i: int, mid: str):
    r = await client.post(f"{BASE}/v1/chat/completions", json={
        "model": mid, "messages": [{"role": "user", "content": prompt(i)}],
        "max_tokens": 300, "temperature": 0}, timeout=900)
    body = r.json() if r.status_code == 200 else r.text
    return r.status_code, body


async def main():
    async with httpx.AsyncClient() as client:
        models = (await client.get(f"{BASE}/v1/models")).json()
        mid = models["data"][0]["id"]
        res = await asyncio.gather(*(one(client, i, mid) for i in range(16)))
        for i, (code, body) in enumerate(res):
            u = body["usage"] if code == 200 else body
            print(i, code, u if code != 200 else
                  (u["prompt_tokens"], u["completion_tokens"], u["prompt_tokens_details"],
                   body["choices"][0]["finish_reason"]))
        metrics = (await client.get(f"{BASE}/metrics")).text
        for line in metrics.splitlines():
            if line.startswith(("ullm_preemptions_total", "ullm_kv_blocks", "ullm_requests")):
                print(line)
        print("health", (await client.get(f"{BASE}/health")).text)


asyncio.run(main())
