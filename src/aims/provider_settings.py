"""Runtime provider switching store (`<data_dir>/settings.json`) and availability detection."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from aims.config import Settings
from aims.llm.base import LLMProvider
from aims.llm.cli_provider import CLI_TOOLS, resolve_cli_binary
from aims.llm.factory import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_OPENAI_MODEL,
    ProviderInfo,
    create_provider,
    detect_provider_info,
)

SETTINGS_FILENAME = "settings.json"
CLI_PROVIDER_ORDER: tuple[str, ...] = (
    "grok-cli",
    "claude-cli",
    "gemini-cli",
    "chatgpt-cli",
)

ProviderKind = Literal["api", "subscription", "offline"]


@dataclass(slots=True)
class ProviderOption:
    """Selectable LLM provider entry with runtime availability metadata."""

    id: str
    label: str
    kind: ProviderKind
    available: bool
    detail: str
    default_model: str | None
    active: bool


def _settings_path(settings: Settings) -> Path:
    return settings.data_dir / SETTINGS_FILENAME


def _atomic_write_json(path: Path, payload: dict[str, str | None]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def load_runtime_choice(settings: Settings) -> tuple[str, str | None] | None:
    """Load persisted `(provider, model)` override from `<data_dir>/settings.json`."""
    path = _settings_path(settings)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    provider_val = raw.get("provider")
    if not isinstance(provider_val, str) or not provider_val.strip():
        return None
    provider = provider_val.strip().lower()
    model_val = raw.get("model")
    model = _real_model(model_val) if isinstance(model_val, str) else None
    return (provider, model)


def effective_settings(settings: Settings) -> Settings:
    """Return a copy of `settings` with provider/model overridden by any stored runtime choice."""
    choice = load_runtime_choice(settings)
    if choice is None:
        return settings.model_copy()
    provider, model = choice
    return settings.model_copy(update={"provider": provider, "model": model})


def active_provider_info(settings: Settings) -> ProviderInfo:
    """Resolve the active provider metadata using `effective_settings(settings)`."""
    return detect_provider_info(effective_settings(settings))


def create_active_provider(settings: Settings) -> LLMProvider | None:
    """Instantiate the active LLMProvider using `effective_settings(settings)`."""
    return create_provider(effective_settings(settings))


def list_provider_options(settings: Settings) -> list[ProviderOption]:
    """Return all selectable provider options in fixed UI order without exposing secrets."""
    active_name = active_provider_info(settings).name
    options: list[ProviderOption] = []

    for pid in CLI_PROVIDER_ORDER:
        tool = CLI_TOOLS[pid]
        binary_path = resolve_cli_binary(tool.binary)
        available = binary_path is not None
        detail = (
            f"{tool.binary} CLI found at {_short_path(binary_path)}"
            if binary_path
            else f"{tool.binary} CLI not installed"
        )
        options.append(
            ProviderOption(
                id=pid,
                label=tool.label,
                kind="subscription",
                available=available,
                detail=detail,
                default_model=f"{tool.binary} default",
                active=active_name == pid,
            )
        )

    has_anthropic = settings.has_anthropic_credentials()
    options.append(
        ProviderOption(
            id="anthropic",
            label="Anthropic",
            kind="api",
            available=has_anthropic,
            detail="API key set" if has_anthropic else "no key set",
            default_model=DEFAULT_ANTHROPIC_MODEL,
            active=active_name == "anthropic",
        )
    )

    has_openai = settings.has_openai_credentials()
    options.append(
        ProviderOption(
            id="openai",
            label="OpenAI",
            kind="api",
            available=has_openai,
            detail="API key set" if has_openai else "no key set",
            default_model=DEFAULT_OPENAI_MODEL,
            active=active_name == "openai",
        )
    )

    options.append(
        ProviderOption(
            id="none",
            label="Evidence only — no AI",
            kind="offline",
            available=True,
            detail="Retrieve sources without AI synthesis",
            default_model=None,
            active=active_name == "none",
        )
    )

    if os.environ.get("AIMS_ENABLE_MOCK") == "1":
        options.append(
            ProviderOption(
                id="mock",
                label="Mock (offline deterministic)",
                kind="offline",
                available=True,
                detail="Offline deterministic mock provider",
                default_model="mock-deterministic-v2",
                active=active_name == "mock",
            )
        )

    return options


def _short_path(path: object) -> str:
    """Show paths under the home folder as ``~/...`` so the user name is not displayed."""
    text = str(path)
    home = str(Path.home())
    return "~" + text[len(home) :] if text == home or text.startswith(home + "/") else text


def _real_model(model: str | None) -> str | None:
    """Drop display placeholders such as "grok default" so they are never passed to a CLI."""
    clean = (model or "").strip()
    if not clean or clean.lower().endswith(" default"):
        return None
    return clean


def save_runtime_choice(
    settings: Settings,
    provider: str,
    model: str | None = None,
) -> None:
    """Validate and atomically persist `(provider, model)` to `<data_dir>/settings.json`."""
    clean_provider = (provider or "").strip().lower()
    clean_model = _real_model(model)

    options_by_id = {opt.id: opt for opt in list_provider_options(settings)}
    opt = options_by_id.get(clean_provider)
    if opt is None:
        raise ValueError(f"Unknown provider '{clean_provider}'.")
    if not opt.available:
        raise ValueError(f"Provider '{clean_provider}' is not available ({opt.detail}).")

    _atomic_write_json(
        _settings_path(settings),
        {"provider": clean_provider, "model": clean_model},
    )
