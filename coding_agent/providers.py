"""Where the model runs. The default is the Anthropic API. OpenRouter is the second choice.

OpenRouter has an Anthropic-compatible endpoint, so the same loop and the same SDK work. The models
there are not Claude models, so the loop leaves out the Claude-only request fields (adaptive thinking,
effort, prompt-cache control, eager tool-input streaming). See `compat` in loop.run_agent.
"""

from __future__ import annotations

import os
from pathlib import Path

import anthropic

OPENROUTER_BASE_URL = "https://openrouter.ai/api"
OPENROUTER_KEY_NAME = "OPENROUTER_API_KEY"
OPENROUTER_MODELS = {  # short name -> OpenRouter model id
    "deepseek-v4-pro": "deepseek/deepseek-v4-pro",
    "glm-5.3": "z-ai/glm-5.3",
}


class ProviderError(RuntimeError):
    pass


def read_secret(name: str, env_file: str | Path | None = None) -> str | None:
    """The environment variable `name`; if it is not set, the line `name=value` of `env_file`.

    Only the one name is read from the file. The value is never printed or logged.
    """
    value = os.environ.get(name)
    if value:
        return value
    if env_file and Path(env_file).is_file():
        for line in Path(env_file).read_text(encoding="utf-8").splitlines():
            key, sep, val = line.strip().partition("=")
            if sep and key.removeprefix("export ").strip() == name:
                return val.strip().strip("\"'") or None
    return None


def resolve_model(provider: str, model: str) -> str:
    if provider == "openrouter":
        return OPENROUTER_MODELS.get(model, model)
    return model


def make_client(provider: str, env_file: str | Path | None = None) -> anthropic.Anthropic | None:
    """Return a client for the provider. None means: use the SDK default (Anthropic)."""
    if provider == "anthropic":
        return None
    if provider == "openrouter":
        key = read_secret(OPENROUTER_KEY_NAME, env_file)
        if not key:
            raise ProviderError(f"{OPENROUTER_KEY_NAME} is not set. Set it in the environment, or use --env-file.")
        return anthropic.Anthropic(base_url=OPENROUTER_BASE_URL, auth_token=key, api_key=None, max_retries=3)
    raise ProviderError(f"unknown provider '{provider}'.")
