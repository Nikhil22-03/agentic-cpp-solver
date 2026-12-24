import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from types import SimpleNamespace

import openai

from bench.common import digest, json_text
from parsing import message_text

TOKEN_CAP = 16384
MAX_TRIES = 8


class InfraError(BaseException):
    """An unusable benchmark run, even if a pipeline node catches Exception."""


def retry_after(response):
    header = response.headers.get("retry-after") if response is not None else None
    if header:
        try:
            return float(header)
        except ValueError:
            try:
                date = parsedate_to_datetime(header)
                return (date - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError):
                pass
    return 0


def graph_node():
    try:
        from langgraph.config import get_config
        return get_config().get("metadata", {}).get("langgraph_node")
    except (ImportError, RuntimeError):
        return None


class Recorder:
    def __init__(self, arm, problem_id, *, client=None, sleep=time.sleep):
        self.arm = arm
        self.problem_id = problem_id
        self.calls = []
        self.infra_error = None
        self.sleep = sleep
        self.chat = SimpleNamespace(completions=self)
        if client is None:
            try:
                base_url, api_key = os.environ["BENCH_BASE_URL"], os.environ["BENCH_API_KEY"]
                if not base_url.strip() or not api_key.strip():
                    raise ValueError("BENCH_BASE_URL and BENCH_API_KEY must be nonempty")
                client = openai.OpenAI(
                    base_url=base_url, api_key=api_key, max_retries=0, timeout=900,
                )
            except (KeyError, ValueError, openai.OpenAIError) as exc:
                raise InfraError(f"Client configuration: {exc}") from exc
        self.client = client

    def create(self, *, messages, model, temperature, max_tokens):
        index = len(self.calls) + 1
        seed = int(digest(json_text([self.arm, self.problem_id, index]))[:8], 16) & 0x7fffffff
        row = {
            "index": index, "node": graph_node(), "messages": messages,
            "reply": None, "reasoning": None, "finish_reason": None,
            "prompt_tokens": None, "completion_tokens": None,
            "seed": seed, "temperature": temperature, "max_tokens": TOKEN_CAP, "errors": [],
        }
        self.calls.append(row)
        start = time.monotonic()
        try:
            for attempt in range(1, MAX_TRIES + 1):
                row["attempts"] = attempt
                try:
                    response = self.client.chat.completions.create(
                        messages=messages, model=model, temperature=temperature,
                        max_tokens=TOKEN_CAP, seed=seed,
                    )
                    choice = response.choices[0]
                    message = choice.message
                    usage = getattr(response, "usage", None)
                    row.update(
                        reply=message_text(message.content),
                        reasoning=getattr(message, "reasoning_content", None) or getattr(message, "reasoning", None),
                        finish_reason=choice.finish_reason,
                        prompt_tokens=getattr(usage, "prompt_tokens", None),
                        completion_tokens=getattr(usage, "completion_tokens", None),
                    )
                    return response
                except (openai.APIError, AttributeError, IndexError, TypeError, ValueError) as exc:
                    status = getattr(exc, "status_code", None)
                    retry = isinstance(exc, openai.APIConnectionError) or status == 429 or (
                        status is not None and 500 <= status < 600
                    )
                    error = f"{type(exc).__name__}: {exc}"
                    row["errors"].append(error)
                    if not retry or attempt == MAX_TRIES:
                        self.infra_error = error
                        raise InfraError(error) from exc
                    delay = retry_after(getattr(exc, "response", None))
                    self.sleep(min(60, max(delay, 2 ** (attempt - 1))))
        finally:
            row["seconds"] = time.monotonic() - start
