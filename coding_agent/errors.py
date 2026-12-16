"""Typed errors of a model call (docs/TEMPORAL_PLAN.md, section 7).

The SDK raises one family of errors. What the system must do about each one is different, so each
gets its own type:

  OutOfCredits   no balance left. Retrying does not help. A person tops up, then the run continues.
  RateLimited    HTTP 429. Retry after a wait.
  Unavailable    HTTP 5xx, overloaded, or no connection. Retry after a wait.
  BadRequest     any other 4xx. The same request will fail again. No retry.

`classify(error)` turns an SDK error into one of these. `retryable` tells a retry policy what to do,
and `kind` is the name that Temporal records as the error type.
"""

from __future__ import annotations

import anthropic

# The Anthropic API says 400 "credit balance is too low". OpenRouter says 402.
_NO_CREDIT_WORDS = ("credit balance", "insufficient credit", "insufficient funds", "out of credit", "payment required")


class ModelError(Exception):
    kind = "ModelError"
    retryable = False


class OutOfCredits(ModelError):
    kind = "OutOfCredits"


class RateLimited(ModelError):
    kind = "RateLimited"
    retryable = True


class Unavailable(ModelError):
    kind = "Unavailable"
    retryable = True


class BadRequest(ModelError):
    kind = "BadRequest"


ERROR_TYPES = {cls.kind: cls for cls in (OutOfCredits, RateLimited, Unavailable, BadRequest)}


def classify(error: BaseException) -> ModelError | None:
    """The typed error for an SDK error, or None if `error` is not an API error."""
    if isinstance(error, ModelError):
        return error
    if isinstance(error, anthropic.APIConnectionError):  # also the timeouts
        return Unavailable("could not reach the API.")
    if not isinstance(error, anthropic.APIStatusError):
        return None
    status = error.status_code
    message = f"API error, HTTP status {status}: {error.message}"
    if status == 402 or (status in (400, 403) and any(w in str(error.message).lower() for w in _NO_CREDIT_WORDS)):
        return OutOfCredits(f"out of credits. {message}")
    if status == 429:
        return RateLimited("rate limited. Wait and run again.")
    if status >= 500 or status == 408:
        return Unavailable(message)
    return BadRequest(message)
