import pytest

from coding_agent import providers


def test_reads_only_the_named_key_from_the_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    env = tmp_path / "e"
    env.write_text("OTHER=abc\nexport OPENROUTER_API_KEY='sk-or-1'\n")
    assert providers.read_secret("OPENROUTER_API_KEY", env) == "sk-or-1"
    assert providers.read_secret("MISSING", env) is None
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-env")
    assert providers.read_secret("OPENROUTER_API_KEY", env) == "from-env"


def test_client_and_models(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert providers.make_client("anthropic") is None
    with pytest.raises(providers.ProviderError, match="not set"):
        providers.make_client("openrouter")
    env = tmp_path / "e"
    env.write_text("OPENROUTER_API_KEY=sk-or-2\n")
    client = providers.make_client("openrouter", env)
    assert str(client.base_url).startswith("https://openrouter.ai/api")
    assert providers.resolve_model("openrouter", "deepseek-v4-pro") == "deepseek/deepseek-v4-pro"
    assert providers.resolve_model("openrouter", "glm-5.3") == "z-ai/glm-5.3"
    assert providers.resolve_model("anthropic", "glm-5.3") == "glm-5.3"
