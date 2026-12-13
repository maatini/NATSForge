"""models.toml routing: per-role provider/model with env fallback."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchestrator.models import (
    LLM_ROLES,
    ModelConfigError,
    agent_effort,
    agent_fallback_model,
    agent_fallback_session,
    agent_model,
    agent_provider_name,
    agent_sdk_env,
    load_model_config,
    role_has_key,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "models.example.toml"

MODEL_ENV_KEYS = (
    "FACTORY_MODELS",
    "FACTORY_MODEL",
    "FACTORY_MODEL_TRIAGE",
    "FACTORY_MODEL_RESEARCHER",
    "FACTORY_MODEL_PLANNER",
    "FACTORY_MODEL_TESTER",
    "FACTORY_MODEL_BUILDER",
    "FACTORY_MODEL_REVIEWER",
    "FACTORY_EFFORT",
    "FACTORY_EFFORT_TRIAGE",
    "FACTORY_EFFORT_RESEARCHER",
    "FACTORY_EFFORT_PLANNER",
    "FACTORY_EFFORT_TESTER",
    "FACTORY_EFFORT_BUILDER",
    "FACTORY_EFFORT_REVIEWER",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
)


@pytest.fixture(autouse=True)
def _clean_model_env(monkeypatch: pytest.MonkeyPatch):
    for key in MODEL_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "models.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _use(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setenv("FACTORY_MODELS", str(path))


OPENROUTER_TOML = """
[providers.openrouter]
base_url = "https://openrouter.ai/api"
api_key_env = "OPENROUTER_API_KEY"

[providers.deepseek]
base_url = "https://api.deepseek.com/anthropic"
api_key_env = "DEEPSEEK_API_KEY"

[roles.builder]
provider = "openrouter"
model = "meta/muse-ember-1.1:free"
effort = "xhigh"
fallback_provider = "deepseek"
fallback_model = "deepseek-flash"

[roles.reviewer]
provider = "deepseek"
model = "deepseek-flash"
"""


def test_example_file_declares_openrouter_muse_ember_with_deepseek_fallback():
    config = load_model_config(EXAMPLE)
    assert config is not None
    assert config.providers["openrouter"].base_url == "https://openrouter.ai/api"
    assert config.providers["openrouter"].api_key_env == "OPENROUTER_API_KEY"
    expected_effort = {
        "researcher": "medium",
        "planner": "high",
        "tester": "high",
        "builder": "xhigh",
        "reviewer": "high",
    }
    for role in ("researcher", "planner", "tester", "builder", "reviewer"):
        binding = config.roles[role]
        assert binding.provider == "openrouter"
        assert binding.model == "meta/muse-ember-1.1:free"
        assert binding.effort == expected_effort[role]
        assert binding.fallback_provider == "deepseek"
        assert binding.fallback_model == "deepseek-flash"


def test_missing_file_falls_back_to_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _use(monkeypatch, tmp_path / "absent.toml")
    assert load_model_config() is None
    monkeypatch.setenv("FACTORY_MODEL", "global-model")
    assert agent_model("builder") == "global-model"
    assert agent_sdk_env("builder") == {}
    assert agent_fallback_model("builder") is None


def test_toml_model_beats_factory_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    monkeypatch.setenv("FACTORY_MODEL", "global-model")
    assert agent_model("builder") == "meta/muse-ember-1.1:free"
    assert agent_model("reviewer") == "deepseek-flash"
    # A role without a binding still uses FACTORY_MODEL.
    assert agent_model("planner") == "global-model"


def test_role_env_override_wins_over_toml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    monkeypatch.setenv("FACTORY_MODEL_BUILDER", "override-model")
    assert agent_model("builder") == "override-model"
    # The override keeps the global env behaviour: no provider routing,
    # no toml fallback model.
    assert agent_provider_name("builder") == "openrouter"
    assert agent_sdk_env("builder") == {}
    assert agent_fallback_model("builder") is None


def test_fallback_model_only_with_fallback_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    assert agent_fallback_model("builder") == "deepseek-flash"
    assert agent_fallback_model("reviewer") is None


def test_sdk_env_injects_provider_key_and_base_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.deepseek.com/anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-deepseek")
    env = agent_sdk_env("builder")
    assert env == {
        "ANTHROPIC_BASE_URL": "https://openrouter.ai/api",
        "ANTHROPIC_API_KEY": "sk-or-test",
    }
    # The reviewer runs on DeepSeek with its own key variable.
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds")
    assert agent_sdk_env("reviewer")["ANTHROPIC_API_KEY"] == "sk-ds"


def test_sdk_env_clears_global_url_for_native_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    toml = """
[providers.anthropic]
api_key_env = "ANTHROPIC_API_KEY"

[roles.planner]
provider = "anthropic"
model = "claude-sonnet-4-5"
"""
    _use(monkeypatch, _write(tmp_path, toml))
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.deepseek.com/anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
    env = agent_sdk_env("planner")
    # Empty string clears the inherited DeepSeek endpoint in the SDK.
    assert env["ANTHROPIC_BASE_URL"] == ""
    assert env["ANTHROPIC_API_KEY"] == "sk-ant"


def test_role_has_key_follows_provider_binding(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-deepseek")
    # Builder is bound to OpenRouter: the global key does not count.
    assert role_has_key("builder") is False
    assert role_has_key("planner") is True
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    assert role_has_key("builder") is True


def test_invalid_toml_fails_loudly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _use(monkeypatch, _write(tmp_path, "[roles.builder\n"))
    with pytest.raises(ModelConfigError):
        load_model_config()


def test_unknown_role_and_provider_are_rejected(tmp_path: Path):
    bad_role = _write(tmp_path, '[roles.wizard]\nmodel = "x"\n')
    with pytest.raises(ModelConfigError, match="unknown role"):
        load_model_config(bad_role)
    bad_provider = _write(
        tmp_path, '[roles.builder]\nprovider = "nope"\nmodel = "x"\n'
    )
    with pytest.raises(ModelConfigError, match="unknown provider"):
        load_model_config(bad_provider)


def test_fallback_model_without_provider_is_rejected(tmp_path: Path):
    path = _write(tmp_path, '[roles.builder]\nfallback_model = "deepseek-flash"\n')
    with pytest.raises(ModelConfigError, match="fallback_model"):
        load_model_config(path)


def test_effort_resolution_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    # TOML effort wins over the global env value.
    monkeypatch.setenv("FACTORY_EFFORT", "low")
    assert agent_effort("builder") == "xhigh"
    # A role without a TOML effort falls back to FACTORY_EFFORT.
    assert agent_effort("reviewer") == "low"
    # The per-role env override wins over the TOML file...
    monkeypatch.setenv("FACTORY_EFFORT_BUILDER", "max")
    assert agent_effort("builder") == "max"
    # ...and does not disable provider routing (orthogonal knobs).
    assert agent_provider_name("builder") == "openrouter"
    assert agent_sdk_env("builder") != {}


def test_effort_env_without_toml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    _use(monkeypatch, tmp_path / "absent.toml")
    assert agent_effort("planner") is None
    monkeypatch.setenv("FACTORY_EFFORT", "HIGH")
    assert agent_effort("planner") == "high"
    monkeypatch.setenv("FACTORY_EFFORT_PLANNER", " low ")
    assert agent_effort("planner") == "low"


def test_invalid_effort_values_fail_loudly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    bad_toml = _write(tmp_path, '[roles.builder]\neffort = "turbo"\n')
    with pytest.raises(ModelConfigError, match="effort"):
        load_model_config(bad_toml)
    _use(monkeypatch, tmp_path / "absent.toml")
    monkeypatch.setenv("FACTORY_EFFORT", "brutal")
    with pytest.raises(ModelConfigError, match="FACTORY_EFFORT"):
        agent_effort("builder")


def test_fallback_session_cross_provider_uses_fallback_provider_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    # The SDK fallback_model only changes the model name inside one
    # session against the primary endpoint. A cross-provider fallback
    # therefore needs a *new* session whose env points at the fallback
    # provider (base URL + its key) -- that is what this binding returns.
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    assert agent_fallback_session("builder") == (
        "deepseek-flash",
        {
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_API_KEY": "sk-deepseek",
        },
    )
    # Reviewer declares no fallback model at all.
    assert agent_fallback_session("reviewer") is None


def test_fallback_session_same_provider_keeps_primary_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _use(
        monkeypatch,
        _write(
            tmp_path,
            OPENROUTER_TOML
            + "\n[roles.tester]\nprovider = \"openrouter\"\n"
            + 'model = "meta/muse-ember-1.1:free"\n'
            + 'fallback_model = "deepseek/deepseek-v4.1-flash"\n',
        ),
    )
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    assert agent_fallback_session("tester") == (
        "deepseek/deepseek-v4.1-flash",
        {
            "ANTHROPIC_BASE_URL": "https://openrouter.ai/api",
            "ANTHROPIC_API_KEY": "sk-or-test",
        },
    )


def test_fallback_session_disabled_by_role_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _use(monkeypatch, _write(tmp_path, OPENROUTER_TOML))
    monkeypatch.setenv("FACTORY_MODEL_BUILDER", "override-model")
    assert agent_fallback_session("builder") is None


def test_mixed_profile_routes_all_roles_across_providers(monkeypatch):
    _use(monkeypatch, EXAMPLE.with_name("models.mixed.example.toml"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-test")
    config = load_model_config()
    assert config is not None
    assert set(config.roles) == set(LLM_ROLES)
    assert agent_effort("triage") == "medium"
    for role in LLM_ROLES:
        primary = "openrouter" if role == "reviewer" else "deepseek"
        secondary = "deepseek" if role == "reviewer" else "openrouter"
        assert agent_provider_name(role) == primary
        assert agent_sdk_env(role)["ANTHROPIC_API_KEY"] == f"{primary}-test"
        fallback_model, env = agent_fallback_session(role)
        assert env["ANTHROPIC_API_KEY"] == f"{secondary}-test"
        assert env["ANTHROPIC_BASE_URL"] != agent_sdk_env(role)["ANTHROPIC_BASE_URL"]
        assert fallback_model != agent_model(role)
        assert fallback_model == agent_model("builder" if role == "reviewer" else "reviewer")
    assert agent_model("builder") != agent_model("reviewer")
