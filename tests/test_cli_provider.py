"""Offline unit tests for CLIProvider, factory integration, and web provider display."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from aims.config import Settings
from aims.llm.base import LLMError
from aims.llm.cli_provider import (
    CLI_TOOLS,
    MAX_ARGV_PROMPT_CHARS,
    CLIProvider,
    detect_cli_tools,
    extract_json_object,
)
from aims.llm.factory import create_provider, detect_provider_info
from aims.web.app import create_app
from tests.conftest import make_mock_transport, make_settings


class _DemoOutput(BaseModel):
    answer: str
    score: int


def _install_fake_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    binary_name: str,
    body: str,
    *,
    isolated_path: bool = False,
) -> Path:
    """Write an executable Python script named `binary_name` into `tmp_path/bin` on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / binary_name
    script.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    if isolated_path:
        monkeypatch.setenv("PATH", str(bin_dir))
    else:
        existing = os.environ.get("PATH", "")
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{existing}")
    return script


async def test_grok_cli_happy_path_and_model_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "grok",
        """
import json, os, sys
argv = sys.argv[1:]
assert "-p" in argv, f"missing -p in {argv}"
prompt = argv[argv.index("-p") + 1]
assert "SYS_MARKER" in prompt and "USER_MARKER" in prompt
assert "--output-format" in argv and argv[argv.index("--output-format") + 1] == "plain"
assert "--disable-web-search" in argv
assert "--no-memory" in argv
assert "--no-subagents" in argv
assert "--max-turns" in argv and argv[argv.index("--max-turns") + 1] == "1"
assert "--cwd" in argv and os.path.isdir(argv[argv.index("--cwd") + 1])
assert "-m" in argv and argv[argv.index("-m") + 1] == "grok-4.5"
print(json.dumps({"answer": "from-grok", "score": 9}))
""",
    )

    provider = CLIProvider("grok-cli", model="grok-4.5")
    assert provider.name == "grok-cli"
    assert provider.model == "grok-4.5"

    out = await provider.generate(system="SYS_MARKER", user="USER_MARKER", schema=_DemoOutput)
    assert out == _DemoOutput(answer="from-grok", score=9)


async def test_claude_cli_happy_path_stdin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "claude",
        """
import json, sys
argv = sys.argv[1:]
assert "-p" in argv
assert "--output-format" in argv and argv[argv.index("--output-format") + 1] == "text"
assert "--tools" in argv and argv[argv.index("--tools") + 1] == ""
assert "--no-session-persistence" in argv
assert "--model" not in argv
prompt = sys.stdin.read()
assert "SYS_CLAUDE" in prompt and "USER_CLAUDE" in prompt
print(json.dumps({"answer": "from-claude", "score": 8}))
""",
    )

    provider = CLIProvider("claude-cli")
    assert provider.model == "claude default"

    out = await provider.generate(system="SYS_CLAUDE", user="USER_CLAUDE", schema=_DemoOutput)
    assert out == _DemoOutput(answer="from-claude", score=8)


async def test_gemini_cli_happy_path_argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "agy",
        """
import json, sys
argv = sys.argv[1:]
assert "--print" in argv
prompt = argv[argv.index("--print") + 1]
assert "SYS_AGY" in prompt and "USER_AGY" in prompt
assert "--output-format" in argv and argv[argv.index("--output-format") + 1] == "text"
assert "--mode" in argv and argv[argv.index("--mode") + 1] == "plan"
assert "--model" in argv and argv[argv.index("--model") + 1] == "gemini-2.5-pro"
print(json.dumps({"answer": "from-agy", "score": 7}))
""",
    )

    provider = CLIProvider("gemini-cli", model="gemini-2.5-pro")
    assert provider.model == "gemini-2.5-pro"

    out = await provider.generate(system="SYS_AGY", user="USER_AGY", schema=_DemoOutput)
    assert out == _DemoOutput(answer="from-agy", score=7)


async def test_chatgpt_cli_happy_path_output_file_and_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "codex",
        """
import json, pathlib, sys
argv = sys.argv[1:]
assert argv[0] == "exec"
assert "--skip-git-repo-check" in argv
assert "--sandbox" in argv and argv[argv.index("--sandbox") + 1] == "read-only"
assert "--output-last-message" in argv
out_path = pathlib.Path(argv[argv.index("--output-last-message") + 1])
assert argv[-1] == "-"
assert "-m" in argv and argv[argv.index("-m") + 1] == "o3"
prompt = sys.stdin.read()
assert "SYS_CODEX" in prompt and "USER_CODEX" in prompt
out_path.write_text(json.dumps({"answer": "from-codex-file", "score": 10}), encoding="utf-8")
print("noisy stdout that should be ignored when output file is non-empty")
""",
    )

    provider = CLIProvider("chatgpt-cli", model="o3")
    out = await provider.generate(system="SYS_CODEX", user="USER_CODEX", schema=_DemoOutput)
    assert out == _DemoOutput(answer="from-codex-file", score=10)


async def test_chatgpt_cli_falls_back_to_stdout_when_output_file_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "codex",
        """
import json, pathlib, sys
argv = sys.argv[1:]
out_path = pathlib.Path(argv[argv.index("--output-last-message") + 1])
out_path.write_text("   \\n", encoding="utf-8")
_ = sys.stdin.read()
print(json.dumps({"answer": "from-stdout-fallback", "score": 5}))
""",
    )

    provider = CLIProvider("chatgpt-cli")
    out = await provider.generate(system="sys", user="usr", schema=_DemoOutput)
    assert out == _DemoOutput(answer="from-stdout-fallback", score=5)


async def test_fenced_and_prose_wrapped_json_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "grok",
        r"""
print('Sure! Here is the structured JSON you asked for:\n```json\n{"answer": "brace {in} \\"string\\"", "score": 42}\n```\nHope this helps!')
""",
    )

    provider = CLIProvider("grok-cli")
    out = await provider.generate(system="sys", user="usr", schema=_DemoOutput)
    assert out == _DemoOutput(answer='brace {in} "string"', score=42)

    # Also test prose-wrapped without fences
    raw = 'Leading prose {"answer": "plain", "score": 3} trailing prose {"ignored": true}'
    assert json.loads(extract_json_object(raw)) == {"answer": "plain", "score": 3}


async def test_invalid_json_then_valid_on_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_file = tmp_path / "attempt_count.txt"
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "claude",
        f"""
import json, pathlib, sys
state = pathlib.Path({str(state_file)!r})
count = int(state.read_text()) if state.exists() else 0
count += 1
state.write_text(str(count))
prompt = sys.stdin.read()
if count == 1:
    print("not valid json at all")
else:
    assert "previous reply" in prompt.lower() or "validation" in prompt.lower()
    print(json.dumps({{"answer": "recovered", "score": 11}}))
""",
    )

    provider = CLIProvider("claude-cli")
    out = await provider.generate(system="sys", user="usr", schema=_DemoOutput)
    assert out == _DemoOutput(answer="recovered", score=11)
    assert state_file.read_text() == "2"


async def test_two_invalid_replies_raise_llm_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "claude",
        """
import sys
_ = sys.stdin.read()
print('{"answer": "missing-score"}')
""",
    )

    provider = CLIProvider("claude-cli")
    with pytest.raises(LLMError, match="after retry"):
        await provider.generate(system="sys", user="usr", schema=_DemoOutput)


async def test_nonzero_exit_raises_llm_error_with_stderr_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "grok",
        """
import sys
sys.stderr.write("PREFIX_" + ("x" * 400) + "_STDERR_TAIL_MARKER")
sys.exit(7)
""",
    )

    provider = CLIProvider("grok-cli")
    with pytest.raises(LLMError) as exc_info:
        await provider.generate(system="sys", user="usr", schema=_DemoOutput)

    msg = str(exc_info.value)
    assert "7" in msg
    assert "_STDERR_TAIL_MARKER" in msg
    assert "PREFIX_" not in msg


async def test_timeout_kills_process_and_raises_llm_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "grok",
        """
import time
time.sleep(10)
""",
    )

    provider = CLIProvider("grok-cli", timeout=1)
    with pytest.raises(LLMError, match="timed out"):
        await provider.generate(system="sys", user="usr", schema=_DemoOutput)


async def test_missing_binary_raises_llm_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_dir = str(tmp_path / "empty_path")
    monkeypatch.setenv("PATH", empty_dir)
    monkeypatch.setattr(
        "aims.llm.cli_provider.augmented_search_path", lambda base_path=None: empty_dir
    )
    provider = CLIProvider("grok-cli")
    with pytest.raises(LLMError, match="grok"):
        await provider.generate(system="sys", user="usr", schema=_DemoOutput)


async def test_long_prompt_uses_prompt_file_for_grok_and_errors_for_agy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "grok",
        """
import json, pathlib, sys
argv = sys.argv[1:]
assert "-p" not in argv
assert "--prompt-file" in argv
prompt_path = pathlib.Path(argv[argv.index("--prompt-file") + 1])
content = prompt_path.read_text(encoding="utf-8")
assert len(content) > 100000
print(json.dumps({"answer": "via-prompt-file", "score": 1}))
""",
    )
    _install_fake_cli(
        tmp_path,
        monkeypatch,
        "agy",
        'print("{}")',
    )

    huge_user = "A" * (MAX_ARGV_PROMPT_CHARS + 50)
    grok = CLIProvider("grok-cli")
    out = await grok.generate(system="sys", user=huge_user, schema=_DemoOutput)
    assert out == _DemoOutput(answer="via-prompt-file", score=1)

    agy = CLIProvider("gemini-cli")
    with pytest.raises(LLMError, match="prompt too long for agy"):
        await agy.generate(system="sys", user=huge_user, schema=_DemoOutput)


def test_factory_creates_cli_provider_for_each_name_and_auto_never_picks_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "AIMS_PROVIDER",
        "AIMS_MODEL",
        "ANTHROPIC_API_KEY",
        "AIMS_ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "AIMS_ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "AIMS_OPENAI_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    # Put all four fake CLIs on PATH
    for tool in CLI_TOOLS.values():
        _install_fake_cli(tmp_path, monkeypatch, tool.binary, 'print("{}")')

    detected = detect_cli_tools()
    assert detected == {"grok": True, "claude": True, "agy": True, "codex": True}

    # auto mode must NOT pick any CLI even when all four are on PATH
    settings_auto = Settings(_env_file=None)
    assert detect_provider_info(settings_auto) == ("none", None, "Evidence-only")
    assert create_provider(settings_auto) is None

    # Explicit creation for each CLI provider name
    for name, tool in CLI_TOOLS.items():
        info = detect_provider_info(settings_auto, override_provider=name)
        assert info.name == name
        assert info.model == f"{tool.binary} default"
        assert info.label == tool.label

        provider = create_provider(settings_auto, override_provider=name)
        assert isinstance(provider, CLIProvider)
        assert provider.name == name
        assert provider.model == f"{tool.binary} default"

        custom = create_provider(settings_auto, override_provider=name, override_model="custom-m")
        assert isinstance(custom, CLIProvider)
        assert custom.model == "custom-m"


def test_web_reports_active_cli_provider(tmp_path: Path) -> None:
    settings_cli = make_settings(tmp_path, provider="grok-cli", model="grok-4.5")
    app_cli = create_app(settings_cli, http_transport=make_mock_transport())
    with TestClient(app_cli, base_url="http://127.0.0.1:8000") as client:
        resp = client.get("/api/providers")
        assert resp.status_code == 200
        active = resp.json()["active"]
        assert active["id"] == "grok-cli"
        assert active["model"] == "grok-4.5"
        assert "Grok" in active["label"]
