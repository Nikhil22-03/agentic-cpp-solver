"""Speed check on two toy problems that are not in the benchmark."""
import json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

URL = f"http://127.0.0.1:{sys.argv[1]}/v1/chat/completions"
PROMPTS = [
    "Write a C++17 program that reads n and n integers from stdin and prints the maximum. Return only a cpp code block.",
    "Write a C++17 program that reads n, k and n integers and prints the number of subarrays whose sum is divisible by k. n up to 200000. Return only a cpp code block.",
]


def ask(i):
    body = {"model": "openai/gpt-oss-20b", "temperature": 0.2, "max_tokens": 16384,
            "messages": [{"role": "user", "content": PROMPTS[i % 2]}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {
        "Content-Type": "application/json", "Authorization": "Bearer " + os.environ["VLLM_API_KEY"]})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=600))
    c = r["choices"][0]
    return dict(s=round(time.time() - t, 1), out=r["usage"]["completion_tokens"], finish=c["finish_reason"],
                has_main="int main" in (c["message"]["content"] or ""), keys=sorted(k for k, v in c["message"].items() if v))


for n in (1, 8):
    t = time.time()
    with ThreadPoolExecutor(n) as ex:
        rows = list(ex.map(ask, range(max(n, 2))))
    dt = time.time() - t
    print(f"concurrency {n}: {sum(r['out'] for r in rows) / dt:.0f} tok/s", json.dumps(rows), flush=True)
print("SMOKE_DONE", flush=True)
