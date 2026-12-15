"""Chapter 3, Topic 30: watch llm.chat() hit errors live and recover.

Needs OPENROUTER_API_KEY and REVIEW_MODEL in .env (or the environment).

  python -m scripts.live_recovery

Real failures where possible: a 0.05s socket timeout, an unresolvable host
(a real dropped connection) and a bad key (a real 401). A rate limit cannot be
summoned on demand, so HTTP 429 is injected. Every scenario except the bad key
ends with a real answer from the model.
"""

import os
import sys
import time
import urllib.error

from reviewer import llm

MSG = [{"role": "user", "content": "Reply with the single word pong."}]


def say(text: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)


def live_sleep(seconds: float) -> None:
    """Count down the backoff wait so the pause is visible, not a frozen screen."""
    for left in range(int(seconds), 0, -1):
        print(f"           ...waiting {left}s before retrying", flush=True)
        time.sleep(1)


def sender(fail_first):
    """A `send` that runs fail_first(attempt, url, timeout) -> (url, timeout, injected) per attempt."""
    count = [0]

    def send(url, headers, body, timeout):
        count[0] += 1
        n = count[0]
        url, timeout, injected = fail_first(n, url, timeout)
        if injected:
            say(f"attempt {n}: INJECTED HTTP 429 (rate limited)")
            return 429, '{"error": {"message": "rate limited"}}'
        try:
            status, raw = llm._openrouter_send(url, headers, body, timeout)
        except llm.LLMTimeout as exc:
            say(f"attempt {n}: ERROR timeout ({exc})")
            raise
        except urllib.error.URLError as exc:
            say(f"attempt {n}: ERROR connection failed ({exc.reason})")
            raise
        say(f"attempt {n}: HTTP {status}" + ("  <- not retryable" if status in (401, 403) else ""))
        return status, raw

    return send


def run(title: str, fail_first, **kw) -> None:
    print(f"\n=== {title}", flush=True)
    try:
        result = llm.chat(MSG, max_tokens=20, send=sender(fail_first), sleep=live_sleep, **kw)
        say(f"RECOVERED: {result.text.strip()!r} from {result.model}")
    except (llm.LLMError, llm.LLMTimeout) as exc:
        say(f"FAILED, gave up: {exc}")


def main() -> None:
    if not os.environ.get("OPENROUTER_API_KEY", "").strip() or not os.environ.get("REVIEW_MODEL", "").strip():
        sys.exit("Set OPENROUTER_API_KEY and REVIEW_MODEL in .env first (see .env.example).")

    # Real timeout: 0.05s is too short for any network round trip; later attempts get 60s.
    run("1. Timeout (real): first two attempts get a 0.05s deadline",
        lambda n, u, t: (u, 0.05 if n <= 2 else t, False))
    # Real network failure: .invalid never resolves (RFC 2606), like a dead connection.
    run("2. Network down (real): first two attempts cannot reach the host",
        lambda n, u, t: ("https://openrouter.invalid/api/v1/chat/completions" if n <= 2 else u, t, False))
    run("3. Rate limit (injected): HTTP 429 three times",
        lambda n, u, t: (u, t, n <= 3))
    # A bad key will never work, so chat() must NOT keep retrying.
    good = os.environ["OPENROUTER_API_KEY"]
    os.environ["OPENROUTER_API_KEY"] = "invalid-key-for-demo"
    run("4. Bad key (real 401): fails at once, no pointless retries", lambda n, u, t: (u, t, False))
    os.environ["OPENROUTER_API_KEY"] = good
    run("5. Permanent outage: every attempt rate limited, 3 attempts max",
        lambda n, u, t: (u, t, True), max_attempts=3)


if __name__ == "__main__":
    main()
