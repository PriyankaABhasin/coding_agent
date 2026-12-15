"""Chapter 3, Topic 30: llm.chat() recovers from rate limits, timeouts and dropped connections.

Needs a real model: OPENROUTER_API_KEY and REVIEW_MODEL (an OpenRouter model id).

  python -m demos.ch3.d04_chat_recovery

Each scenario wraps the REAL network call and makes its first attempts fail the
way a flaky network would. Watch for: the failed attempts, the growing waits
(1s, 2s), then a real answer from the model.
"""

import os
import sys
import time
import urllib.error

from reviewer import llm

MESSAGES = [{"role": "user", "content": "Reply with the single word pong."}]


def flaky(failures: list, log: list):
    """A `send` that raises/returns each planned failure, then calls OpenRouter for real."""
    plan = list(failures)

    def send(url, headers, body, timeout):
        log.append(time.monotonic())
        n = len(log)
        if plan:
            kind = plan.pop(0)
            print(f"  attempt {n}: injected {kind}", flush=True)
            if kind == "429":
                return 429, '{"error": {"message": "rate limited"}}'
            if kind == "dropped connection":
                raise urllib.error.URLError(ConnectionResetError("connection reset"))
            raise llm.LLMTimeout(f"OpenRouter timed out after {timeout:g}s")
        print(f"  attempt {n}: real call to OpenRouter", flush=True)
        return llm._openrouter_send(url, headers, body, timeout)

    return send


def scenario(title: str, failures: list) -> None:
    print(f"\n== {title}", flush=True)
    log: list[float] = []
    start = time.monotonic()
    result = llm.chat(MESSAGES, max_tokens=20, send=flaky(failures, log))
    waits = [f"{b - a:.1f}s" for a, b in zip(log, log[1:])]
    print(f"  -> recovered: {result.text.strip()!r} from {result.model} "
          f"after {len(log)} attempts in {time.monotonic() - start:.1f}s (gaps: {', '.join(waits) or 'none'})")


def main() -> None:
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        sys.exit("Set OPENROUTER_API_KEY (and REVIEW_MODEL) first; see .env.example.")
    scenario("Rate limit: HTTP 429 twice", ["429", "429"])
    scenario("Intermittent network: connection dropped twice", ["dropped connection", "dropped connection"])
    scenario("Timeout: first attempt stalls", ["timeout"])
    # Exhaustion: every attempt fails, so chat() gives up with a clear error.
    print("\n== Permanent outage: every attempt returns 429 (max_attempts=3)")
    log: list[float] = []
    try:
        llm.chat(MESSAGES, max_attempts=3, send=flaky(["429"] * 3, log))
    except llm.LLMError as exc:
        print(f"  -> gave up cleanly after {len(log)} attempts: {exc}")


if __name__ == "__main__":
    main()
