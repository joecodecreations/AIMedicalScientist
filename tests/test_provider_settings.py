"""Offline unit tests for runtime provider switching and augmented CLI PATH resolution."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from aims.llm.cli_provider import CLIProvider, augmented_search_path, resolve_cli_binary
from aims.llm.mock import MockLLMProvider
from aims.provider_settings import (
    active_provider_info,
    create_active_provider,
    effective_settings,
    list_provider_options,
    load_runtime_choice,
    save_runtime_choice,
)
from tests.conftest import make_settings


class _PingOut(BaseModel):
    ok: bool
    path_has_local_bin: bool


def _make_executable(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _isolate_cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate PATH and HOME so no real host CLIs are accidentally discovered."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    empty_path = tmp_path / "empty_bin"
    empty_path.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("PATH", str(empty_path))
    monkeypatch.delenv("AIMS_ENABLE_MOCK", raising=False)
    return fake_home


def test_list_provider_options_order_availability_and_no_secret_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = _isolate_cli_env(tmp_path, monkeypatch)

    # Install only a fake `grok` binary inside a PATH bin dir
    path_bin = tmp_path / "path_bin"
    _make_executable(path_bin / "grok", 'print("{}")')
    monkeypatch.setenv("PATH", str(path_bin))

    # Also ensure standard system dirs don't leak real CLIs by patching shutil.which?
    # Instead, patch augmented_search_path to only include PATH + fake_home/.local/bin for strict isolation
    # while testing real augmented_search_path separately below.
    monkeypatch.setattr(
        "aims.llm.cli_provider.augmented_search_path",
        lambda base_path=None: os.pathsep.join(
            [os.environ.get("PATH", ""), str(fake_home / ".local" / "bin")]
        ),
    )

    secret_anthropic = "sk-ant-SUPER-SECRET-VALUE-999"
    settings = make_settings(
        tmp_path,
        provider="auto",
        anthropic_api_key=secret_anthropic,
        openai_api_key=None,
    )

    options = list_provider_options(settings)
    assert [opt.id for opt in options] == [
        "grok-cli",
        "claude-cli",
        "gemini-cli",
        "chatgpt-cli",
        "anthropic",
        "openai",
        "none",
    ]

    by_id = {opt.id: opt for opt in options}
    assert by_id["grok-cli"].available is True
    assert by_id["grok-cli"].kind == "subscription"
    assert "grok CLI found at" in by_id["grok-cli"].detail

    assert by_id["claude-cli"].available is False
    assert "not installed" in by_id["claude-cli"].detail

    assert by_id["anthropic"].available is True
    assert by_id["anthropic"].kind == "api"
    assert by_id["anthropic"].detail == "API key set"
    assert by_id["anthropic"].active is True

    assert by_id["openai"].available is False
    assert by_id["openai"].detail == "no key set"

    assert by_id["none"].available is True
    assert by_id["none"].label == "Evidence only — no AI"
    assert by_id["none"].kind == "offline"

    # Secret API key must never appear in any option's label or detail
    for opt in options:
        assert secret_anthropic not in opt.label
        assert secret_anthropic not in opt.detail

    # Enabling AIMS_ENABLE_MOCK=1 appends mock option
    monkeypatch.setenv("AIMS_ENABLE_MOCK", "1")
    with_mock = list_provider_options(settings)
    assert [opt.id for opt in with_mock][-1] == "mock"
    assert with_mock[-1].available is True


def test_save_runtime_choice_validation_effective_settings_and_factory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = _isolate_cli_env(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "aims.llm.cli_provider.augmented_search_path",
        lambda base_path=None: os.pathsep.join(
            [os.environ.get("PATH", ""), str(fake_home / ".local" / "bin")]
        ),
    )

    settings = make_settings(tmp_path, provider="auto", openai_api_key="sk-test-openai")
    assert load_runtime_choice(settings) is None
    assert active_provider_info(settings).name == "openai"

    # Reject unknown provider
    with pytest.raises(ValueError, match="Unknown provider"):
        save_runtime_choice(settings, "nonexistent-provider", None)

    # Reject unavailable provider (anthropic has no key; grok-cli not installed)
    with pytest.raises(ValueError, match="not available"):
        save_runtime_choice(settings, "anthropic", None)
    with pytest.raises(ValueError, match="not available"):
        save_runtime_choice(settings, "grok-cli", None)

    # Reject mock when AIMS_ENABLE_MOCK is not set
    with pytest.raises(ValueError, match="Unknown provider"):
        save_runtime_choice(settings, "mock", None)

    # Save valid "none" choice and verify effective_settings overrides without mutating original
    save_runtime_choice(settings, "none", None)
    assert load_runtime_choice(settings) == ("none", None)
    assert settings.provider == "auto"  # original unchanged

    eff = effective_settings(settings)
    assert eff.provider == "none"
    assert eff.model is None
    assert active_provider_info(settings).name == "none"
    assert create_active_provider(settings) is None

    # Save mock when enabled and verify create_active_provider builds MockLLMProvider
    monkeypatch.setenv("AIMS_ENABLE_MOCK", "1")
    save_runtime_choice(settings, "mock", "mock-custom-model")
    assert load_runtime_choice(settings) == ("mock", "mock-custom-model")
    assert active_provider_info(settings).name == "mock"
    assert active_provider_info(settings).model == "mock-custom-model"
    provider = create_active_provider(settings)
    assert isinstance(provider, MockLLMProvider)
    assert provider.model == "mock-custom-model"


async def test_augmented_search_path_finds_binary_in_fake_home_local_bin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = _isolate_cli_env(tmp_path, monkeypatch)
    local_bin = fake_home / ".local" / "bin"
    fake_grok = _make_executable(
        local_bin / "grok",
        f"""
import json, os
path_entries = os.environ.get("PATH", "").split(os.pathsep)
print(json.dumps({{"ok": True, "path_has_local_bin": {str(local_bin)!r} in path_entries}}))
""",
    )

    search_path = augmented_search_path()
    assert str(local_bin) in search_path.split(os.pathsep)

    resolved = resolve_cli_binary("grok")
    assert resolved is not None
    assert Path(resolved).resolve() == fake_grok.resolve()

    provider = CLIProvider("grok-cli")
    result = await provider.generate(system="sys", user="usr", schema=_PingOut)
    assert result == _PingOut(ok=True, path_has_local_bin=True)


def test_placeholder_model_label_is_never_saved_or_loaded(tmp_path: Path) -> None:
    """The switcher shows "<cli> default" as a label; it must never reach the CLI as a model."""
    settings = make_settings(tmp_path)
    save_runtime_choice(settings, "none", "grok default")
    assert load_runtime_choice(settings) == ("none", None)
    (settings.data_dir / "settings.json").write_text(
        '{"provider": "none", "model": "grok default"}', encoding="utf-8"
    )
    assert load_runtime_choice(settings) == ("none", None)
    save_runtime_choice(settings, "none", "real-model-1")
    assert load_runtime_choice(settings) == ("none", "real-model-1")
