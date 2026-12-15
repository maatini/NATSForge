"""Per-role LLM model and effort resolution from ``models.toml``.

The file declares named *providers* (base URL + which environment
variable holds the key) and binds each agent role to one provider plus
a model id, with an optional ``fallback_model`` plus an optional
``fallback_provider`` (a fresh SDK session on provider failure, see
:func:`agent_fallback_session`), and an optional ``effort`` level
(``low`` | ``medium`` | ``high`` | ``xhigh`` | ``max``, passed to the
SDK as ``ClaudeAgentOptions.effort``). Keys never live in the TOML
file: a provider names the env var that carries its key
(``OPENROUTER_API_KEY``, ``DEEPSEEK_API_KEY``, ...), and that variable
is injected into the SDK subprocess as ``ANTHROPIC_API_KEY`` by
:func:`agent_sdk_env`. Resolution order per role:

1. ``FACTORY_MODEL_<ROLE>`` / ``FACTORY_EFFORT_<ROLE>`` environment
   overrides (win over the file)
2. the role's ``model`` / ``effort`` in ``models.toml``
   (``FACTORY_MODELS`` env var selects the file, default
   ``models.toml`` next to the repo root, or
   ``FACTORY_ROOT/models.toml`` when ``FACTORY_ROOT`` is set)
3. ``FACTORY_MODEL`` / ``FACTORY_EFFORT``, then the SDK default
   (``None``)

A missing file is not an error: resolution falls through to the
environment exactly as it did before ``models.toml`` existed. A
present but invalid file raises :class:`ModelConfigError` so a broken
config fails loudly instead of silently calling the wrong upstream.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# Mirrors the SDK's ClaudeAgentOptions.effort literal; kept local so
# validation can reject a bad value with a config error instead of an
# opaque SDK failure at call time.
Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")

LLM_ROLES = ("triage", "researcher", "planner", "tester", "builder", "reviewer")


class ModelConfigError(ValueError):
    """models.toml is present but invalid."""


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str | None
    api_key_env: str | None


@dataclass(frozen=True)
class RoleModel:
    role: str
    provider: str | None
    model: str | None
    fallback_model: str | None = None
    fallback_provider: str | None = None
    effort: Effort | None = None


@dataclass(frozen=True)
class ModelConfig:
    providers: dict[str, Provider]
    roles: dict[str, RoleModel]


def _invalid(detail: str) -> ModelConfigError:
    return ModelConfigError(f"invalid models.toml: {detail}")


def models_config_path() -> Path:
    root = os.environ.get("FACTORY_ROOT")
    override = os.environ.get("FACTORY_MODELS")
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute() and root:
            # Agents run with cwd=worktree; a relative override is
            # anchored at the factory root, not the worktree.
            path = Path(root) / path
        return path
    if root:
        return Path(root) / "models.toml"
    return Path(__file__).resolve().parent.parent / "models.toml"


def load_model_config(path: Path | None = None) -> ModelConfig | None:
    """Load and validate models.toml; ``None`` when the file is absent."""
    target = path if path is not None else models_config_path()
    if not target.is_file():
        return None
    try:
        data = tomllib.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise _invalid(f"{target}: {exc}") from exc
    if not isinstance(data, dict):
        raise _invalid("top level must be a TOML table")
    raw_providers = data.get("providers", {})
    raw_roles = data.get("roles", {})
    if not isinstance(raw_providers, dict):
        raise _invalid("[providers] must be a table of provider tables")
    if not isinstance(raw_roles, dict):
        raise _invalid("[roles] must be a table of role tables")

    providers: dict[str, Provider] = {}
    for name, raw in raw_providers.items():
        if not isinstance(raw, dict):
            raise _invalid(f"[providers.{name}] must be a table")
        base_url = raw.get("base_url")
        api_key_env = raw.get("api_key_env")
        if base_url is not None and not isinstance(base_url, str):
            raise _invalid(f"[providers.{name}].base_url must be a string")
        if api_key_env is not None and not isinstance(api_key_env, str):
            raise _invalid(f"[providers.{name}].api_key_env must be a string")
        providers[name] = Provider(
            name=name,
            base_url=base_url or None,
            api_key_env=api_key_env or None,
        )

    roles: dict[str, RoleModel] = {}
    for role, raw in raw_roles.items():
        if role not in LLM_ROLES:
            raise _invalid(f"unknown role {role!r} (expected one of {', '.join(LLM_ROLES)})")
        if not isinstance(raw, dict):
            raise _invalid(f"[roles.{role}] must be a table")
        fields: dict[str, str | None] = {}
        for key in ("provider", "model", "fallback_model", "fallback_provider", "effort"):
            value = raw.get(key)
            if value is not None and not isinstance(value, str):
                raise _invalid(f"[roles.{role}].{key} must be a string")
            fields[key] = value or None
        for key in ("provider", "fallback_provider"):
            provider = fields[key]
            if provider is not None and provider not in providers:
                raise _invalid(f"[roles.{role}].{key} names unknown provider {provider!r}")
        if fields["fallback_model"] and not fields["fallback_provider"] and not fields["provider"]:
            raise _invalid(
                f"[roles.{role}].fallback_model needs a provider or fallback_provider"
            )
        effort = fields["effort"]
        if effort is not None and effort not in EFFORT_LEVELS:
            raise _invalid(
                f"[roles.{role}].effort must be one of {', '.join(EFFORT_LEVELS)}"
                f" (got {effort!r})"
            )
        roles[role] = RoleModel(
            role=role,
            provider=fields["provider"],
            model=fields["model"],
            fallback_model=fields["fallback_model"],
            fallback_provider=fields["fallback_provider"],
            effort=effort,  # type: ignore[arg-type]
        )
    return ModelConfig(providers=providers, roles=roles)


def _load_or_none() -> ModelConfig | None:
    return load_model_config()


def resolve_role(role: str) -> RoleModel | None:
    """Effective binding for one role; ``None`` means plain env resolution."""
    config = _load_or_none()
    if config is None:
        return None
    return config.roles.get(role)


def agent_model(role: str) -> str | None:
    """FACTORY_MODEL_<ROLE> > models.toml role model > FACTORY_MODEL > None."""
    env_override = os.environ.get(f"FACTORY_MODEL_{role.upper()}")
    if env_override:
        return env_override
    binding = resolve_role(role)
    if binding is not None and binding.model:
        return binding.model
    return os.environ.get("FACTORY_MODEL") or None


def _normalize_effort(value: str | None, *, source: str) -> Effort | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if not normalized:
        return None
    if normalized not in EFFORT_LEVELS:
        raise ModelConfigError(
            f"invalid effort from {source}: {value!r}"
            f" (expected one of {', '.join(EFFORT_LEVELS)})"
        )
    return normalized  # type: ignore[return-value]


def agent_effort(role: str) -> Effort | None:
    """FACTORY_EFFORT_<ROLE> > models.toml role effort > FACTORY_EFFORT > None.

    Unlike the model/provider routing, an effort override does not
    disable the role's provider binding: effort is an orthogonal knob,
    so ``FACTORY_EFFORT_<ROLE>`` tunes the level while the TOML file
    still picks the upstream. An invalid env value raises
    :class:`ModelConfigError` (fail-closed, same as a bad TOML file).
    """
    role_key = f"FACTORY_EFFORT_{role.upper()}"
    override = _normalize_effort(
        os.environ.get(role_key), source=f"environment variable {role_key}"
    )
    if override is not None:
        return override
    binding = resolve_role(role)
    if binding is not None and binding.effort:
        return binding.effort
    return _normalize_effort(
        os.environ.get("FACTORY_EFFORT"), source="environment variable FACTORY_EFFORT"
    )


def agent_fallback_model(role: str) -> str | None:
    """Same-provider fallback model from models.toml, if declared."""
    binding = resolve_role(role)
    if binding is None or not binding.fallback_provider:
        return None
    if os.environ.get(f"FACTORY_MODEL_{role.upper()}"):
        return None
    return binding.fallback_model


def agent_provider_name(role: str) -> str | None:
    """Provider name bound to the role in models.toml, if any."""
    binding = resolve_role(role)
    return binding.provider if binding is not None else None


def _provider_env(provider: Provider) -> dict[str, str]:
    env: dict[str, str] = {}
    if provider.base_url:
        env["ANTHROPIC_BASE_URL"] = provider.base_url
    if provider.api_key_env:
        # Empty string clears an inherited global key: calling this
        # provider with another provider's key would only fail as a
        # confusing upstream 401.
        env["ANTHROPIC_API_KEY"] = os.environ.get(provider.api_key_env) or ""
    return env


def _provider_session_env(provider: Provider) -> dict[str, str]:
    """SDK env that routes a session to ``provider`` (see agent_sdk_env)."""
    env = _provider_env(provider)
    if provider.base_url is None and "ANTHROPIC_BASE_URL" in os.environ:
        env["ANTHROPIC_BASE_URL"] = ""
    if provider.api_key_env is None and "ANTHROPIC_API_KEY" in os.environ:
        env["ANTHROPIC_API_KEY"] = ""
    return env


def agent_sdk_env(role: str) -> dict[str, str]:
    """Extra ``ClaudeAgentOptions.env`` for one role's SDK subprocess.

    Providers win over the inherited ``ANTHROPIC_BASE_URL``/``ANTHROPIC_API_KEY``
    because ``options.env`` overrides the process environment in the SDK.
    An explicitly empty string clears the inherited value (native
    Anthropic has no base URL). A role without a provider binding gets
    ``{}`` and keeps today's global env behaviour.
    """
    config = _load_or_none()
    if config is None:
        return {}
    binding = config.roles.get(role)
    if binding is None or not binding.provider:
        return {}
    if os.environ.get(f"FACTORY_MODEL_{role.upper()}"):
        return {}
    return _provider_session_env(config.providers[binding.provider])


def agent_fallback_session(role: str) -> tuple[str, dict[str, str]] | None:
    """(fallback model, SDK env) for a *fresh* fallback session, if any.

    The SDK's own ``fallback_model`` only swaps the model name inside
    the running session -- the session keeps talking to the primary
    provider's endpoint, so a model id that only exists on another
    provider fails there with "not a valid model ID". A real
    cross-provider fallback therefore needs a new session whose env
    points at the fallback provider; the harness builds exactly that
    from this binding when the primary session dies with a provider
    error. Without ``fallback_provider`` the fallback runs on the
    primary provider's env with ``fallback_model``. A
    ``FACTORY_MODEL_<ROLE>`` override disables the fallback, matching
    :func:`agent_fallback_model`.
    """
    config = _load_or_none()
    if config is None:
        return None
    binding = config.roles.get(role)
    if binding is None or not binding.fallback_model:
        return None
    if os.environ.get(f"FACTORY_MODEL_{role.upper()}"):
        return None
    if binding.fallback_provider:
        provider = config.providers.get(binding.fallback_provider)
        if provider is None:
            return None
        return binding.fallback_model, _provider_session_env(provider)
    return binding.fallback_model, agent_sdk_env(role)


def role_provider_key_envs(role: str) -> set[str] | None:
    """Environment variable names carrying keys for one role's providers.

    Returns ``None`` when the role uses the global Anthropic environment
    (no models.toml binding, no provider, or a ``FACTORY_MODEL_<ROLE>``
    override). Otherwise returns only the primary provider's key variable
    plus the fallback provider's key variable when a fallback is declared.
    """
    config = _load_or_none()
    if config is None:
        return None
    binding = config.roles.get(role)
    if binding is None or not binding.provider:
        return None
    if os.environ.get(f"FACTORY_MODEL_{role.upper()}"):
        return None
    names: set[str] = set()
    primary = config.providers.get(binding.provider)
    if primary is not None and primary.api_key_env:
        names.add(primary.api_key_env)
    if binding.fallback_model and binding.fallback_provider:
        fallback = config.providers.get(binding.fallback_provider)
        if fallback is not None and fallback.api_key_env:
            names.add(fallback.api_key_env)
    return names


def role_has_key(role: str) -> bool:
    """True when the role's effective provider key is present.

    Mirrors :func:`agent_sdk_env`: a provider-bound role needs its own
    ``api_key_env`` variable; every other role uses the global
    ``ANTHROPIC_API_KEY`` (and a ``FACTORY_MODEL_<ROLE>`` override keeps
    the global behaviour, matching :func:`agent_sdk_env`).
    """
    config = _load_or_none()
    binding = config.roles.get(role) if config is not None else None
    if (
        config is not None
        and binding is not None
        and binding.provider
        and not os.environ.get(f"FACTORY_MODEL_{role.upper()}")
    ):
        provider = config.providers[binding.provider]
        if provider.api_key_env:
            return bool(os.environ.get(provider.api_key_env))
    return bool(os.environ.get("ANTHROPIC_API_KEY"))
