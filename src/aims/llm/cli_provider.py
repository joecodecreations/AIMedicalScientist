"""Subscription CLI LLM provider that shells out to locally signed-in AI CLIs."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError

from aims.llm.base import LLMError

T = TypeVar("T", bound=BaseModel)

MAX_ARGV_PROMPT_CHARS = 100_000
STDERR_TAIL_CHARS = 300

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.DOTALL)

_SEMAPHORE: asyncio.Semaphore | None = None
_SEMAPHORE_LIMIT: int | None = None


_CLI_EFFORTS = frozenset({"low", "medium", "high", "xhigh"})
_TRANSIENT_RETRIES = 2


class _TransientCLIError(LLMError):
    """A CLI run that exited non-zero; usually worth one or two more tries."""


@dataclass(frozen=True, slots=True)
class CLITool:
    """Declarative specification for a supported subscription AI CLI."""

    provider_name: str
    binary: str
    subscription: str
    label: str
    prompt_mode: Literal["argv_flag", "stdin"]
    model_flag: str
    base_args: tuple[str, ...]
    trailing_args: tuple[str, ...] = ()
    prompt_flag: str | None = None
    prompt_file_flag: str | None = None
    cwd_flag: str | None = None
    output_file_flag: str | None = None
    effort_flag: str | None = None
    install_hint: str = ""


CLI_TOOLS: dict[str, CLITool] = {
    "grok-cli": CLITool(
        provider_name="grok-cli",
        binary="grok",
        subscription="Grok / SuperGrok",
        label="Grok subscription (grok CLI)",
        prompt_mode="argv_flag",
        prompt_flag="-p",
        prompt_file_flag="--prompt-file",
        cwd_flag="--cwd",
        model_flag="-m",
        base_args=(
            "--output-format",
            "plain",
            "--disable-web-search",
            "--no-memory",
            "--no-subagents",
            "--max-turns",
            "1",
        ),
        install_hint="Install the `grok` CLI and sign in with your Grok / SuperGrok subscription.",
    ),
    "claude-cli": CLITool(
        provider_name="claude-cli",
        binary="claude",
        subscription="Claude Pro/Max",
        label="Claude subscription (claude CLI)",
        prompt_mode="stdin",
        model_flag="--model",
        base_args=(
            "-p",
            "--output-format",
            "text",
            "--tools",
            "",
            "--no-session-persistence",
        ),
        install_hint="Install Claude Code (`claude`) and sign in with your Claude Pro/Max subscription.",
    ),
    "gemini-cli": CLITool(
        provider_name="gemini-cli",
        binary="agy",
        subscription="Google AI (Antigravity)",
        label="Google AI subscription (agy CLI)",
        prompt_mode="argv_flag",
        prompt_flag="--print",
        model_flag="--model",
        effort_flag="--effort",
        base_args=(
            "--output-format",
            "text",
            "--mode",
            "plan",
        ),
        install_hint="Install the Antigravity CLI (`agy`) and sign in with your Google AI subscription.",
    ),
    "chatgpt-cli": CLITool(
        provider_name="chatgpt-cli",
        binary="codex",
        subscription="ChatGPT Plus/Pro",
        label="ChatGPT subscription (codex CLI)",
        prompt_mode="stdin",
        model_flag="-m",
        output_file_flag="--output-last-message",
        base_args=(
            "exec",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
        ),
        trailing_args=("-",),
        install_hint="Install the OpenAI Codex CLI (`codex`) and sign in with your ChatGPT Plus/Pro subscription.",
    ),
}


def augmented_search_path(base_path: str | None = None) -> str:
    """Build an augmented PATH including common user/Homebrew/npm/bun bin directories.

    Desktop-app processes often do not inherit the interactive shell PATH, so we
    append standard CLI install locations while preserving existing PATH priority.
    """
    raw = os.environ.get("PATH", "") if base_path is None else base_path
    parts: list[str] = [p for p in raw.split(os.pathsep) if p]
    seen: set[str] = set(parts)

    home = Path.home()
    extras: list[Path] = [
        home / ".local" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        home / ".npm-global" / "bin",
        home / ".bun" / "bin",
    ]
    if sys.platform == "win32" or os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            extras.append(Path(appdata) / "npm")
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            extras.append(Path(local_appdata) / "Programs")

    for entry in extras:
        entry_str = str(entry)
        if entry_str not in seen:
            parts.append(entry_str)
            seen.add(entry_str)

    return os.pathsep.join(parts)


def resolve_cli_binary(binary: str, *, base_path: str | None = None) -> str | None:
    """Resolve a CLI binary using the augmented search path (including Windows shims)."""
    search_path = augmented_search_path(base_path)
    resolved = shutil.which(binary, path=search_path)
    if resolved:
        return resolved
    if sys.platform == "win32" or os.name == "nt":
        for suffix in (".cmd", ".exe"):
            if not binary.lower().endswith(suffix):
                resolved = shutil.which(f"{binary}{suffix}", path=search_path)
                if resolved:
                    return resolved
    return None


def detect_cli_tools() -> dict[str, bool]:
    """Return a mapping of each supported CLI binary name to whether it is resolvable."""
    return {tool.binary: resolve_cli_binary(tool.binary) is not None for tool in CLI_TOOLS.values()}


def _get_semaphore(concurrency: int) -> asyncio.Semaphore:
    """Return the module-level concurrency semaphore, initializing or resizing as needed."""
    global _SEMAPHORE, _SEMAPHORE_LIMIT
    limit = max(1, int(concurrency))
    if _SEMAPHORE is None or limit != _SEMAPHORE_LIMIT:
        _SEMAPHORE = asyncio.Semaphore(limit)
        _SEMAPHORE_LIMIT = limit
    return _SEMAPHORE


def _scan_first_json_object(text: str) -> str | None:
    depth = 0
    start: int | None = None
    in_string = False
    escape = False

    for idx, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = idx
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start is not None:
                return text[start : idx + 1]

    return None


def extract_json_object(text: str) -> str:
    """Extract the first balanced top-level `{...}` JSON object from free-form text.

    Strips markdown code fences when present and scans braces while respecting
    JSON strings and backslash escape sequences.
    """
    cleaned = text.strip()
    for match in _FENCE_RE.finditer(cleaned):
        candidate = _scan_first_json_object(match.group(1).strip())
        if candidate is not None:
            return candidate

    candidate = _scan_first_json_object(cleaned)
    if candidate is not None:
        return candidate

    raise ValueError("No balanced JSON object found in CLI output.")


def _build_prompt(system: str, user: str, schema: type[BaseModel]) -> str:
    schema_json = json.dumps(schema.model_json_schema())
    return (
        f"{system}\n\n"
        f"{user}\n\n"
        "Return ONLY one JSON object, no prose, no markdown fences, matching this JSON Schema:\n"
        f"{schema_json}"
    )


class CLIProvider:
    """Async structured-output LLM provider backed by a locally installed AI CLI."""

    def __init__(
        self,
        provider_name: str,
        *,
        model: str | None = None,
        timeout: int = 300,
        concurrency: int = 2,
        effort: str | None = None,
    ) -> None:
        if provider_name not in CLI_TOOLS:
            raise ValueError(
                f"Unknown CLI provider '{provider_name}'. "
                f"Choose from: {', '.join(sorted(CLI_TOOLS))}."
            )
        self._tool = CLI_TOOLS[provider_name]
        self.name = self._tool.provider_name
        explicit = (model or "").strip() or None
        self._explicit_model = explicit
        self.model = explicit or f"{self._tool.binary} default"
        self.timeout = max(1, int(timeout))
        self.concurrency = max(1, int(concurrency))
        cleaned_effort = (effort or "").strip().lower()
        self.effort = cleaned_effort if cleaned_effort in _CLI_EFFORTS else None

    def _resolve_binary(self) -> str:
        resolved = resolve_cli_binary(self._tool.binary)
        if not resolved:
            raise LLMError(
                f"CLI binary '{self._tool.binary}' not found on PATH for provider '{self.name}'. "
                f"{self._tool.install_hint}"
            )
        return resolved

    def _build_argv(
        self,
        binary_path: str,
        prompt: str,
        *,
        cwd_path: Path,
        io_dir: Path,
    ) -> tuple[list[str], bytes | None, Path | None]:
        tool = self._tool
        argv: list[str] = [binary_path]
        stdin_bytes: bytes | None = None
        output_file: Path | None = None

        if tool.prompt_mode == "argv_flag":
            assert tool.prompt_flag is not None
            if len(prompt) > MAX_ARGV_PROMPT_CHARS:
                if tool.prompt_file_flag:
                    prompt_file = io_dir / "prompt.txt"
                    prompt_file.write_text(prompt, encoding="utf-8")
                    argv.extend([tool.prompt_file_flag, str(prompt_file)])
                else:
                    raise LLMError(f"prompt too long for {tool.binary}")
            else:
                argv.extend([tool.prompt_flag, prompt])
            argv.extend(tool.base_args)
        else:
            argv.extend(tool.base_args)
            stdin_bytes = prompt.encode("utf-8")

        if tool.cwd_flag:
            argv.extend([tool.cwd_flag, str(cwd_path)])

        if tool.output_file_flag:
            output_file = io_dir / "last_message.txt"
            argv.extend([tool.output_file_flag, str(output_file)])

        if self._explicit_model:
            argv.extend([tool.model_flag, self._explicit_model])

        if tool.effort_flag and self.effort:
            argv.extend([tool.effort_flag, self.effort])

        if tool.trailing_args:
            argv.extend(tool.trailing_args)

        return argv, stdin_bytes, output_file

    async def _invoke(self, prompt: str) -> str:
        """Run the CLI, retrying transient failures (a busy backend, a dropped start)."""
        last_exc: LLMError | None = None
        for attempt in range(_TRANSIENT_RETRIES + 1):
            try:
                return await self._invoke_once(prompt)
            except _TransientCLIError as exc:
                last_exc = exc
                if attempt < _TRANSIENT_RETRIES:
                    await asyncio.sleep(1.5 * (attempt + 1) + random.uniform(0, 1.5))
        assert last_exc is not None
        raise last_exc

    async def _invoke_once(self, prompt: str) -> str:
        binary_path = self._resolve_binary()
        semaphore = _get_semaphore(self.concurrency)

        async with semaphore:
            with (
                tempfile.TemporaryDirectory(prefix="aims_cli_cwd_") as cwd_str,
                tempfile.TemporaryDirectory(prefix="aims_cli_io_") as io_str,
            ):
                cwd_path = Path(cwd_str)
                io_dir = Path(io_str)
                argv, stdin_bytes, output_file = self._build_argv(
                    binary_path,
                    prompt,
                    cwd_path=cwd_path,
                    io_dir=io_dir,
                )

                sub_env = os.environ.copy()
                sub_env["PATH"] = augmented_search_path()

                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.PIPE
                    if stdin_bytes is not None
                    else asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(cwd_path),
                    env=sub_env,
                )

                try:
                    stdout_b, stderr_b = await asyncio.wait_for(
                        proc.communicate(input=stdin_bytes),
                        timeout=self.timeout,
                    )
                except TimeoutError as exc:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    with contextlib.suppress(Exception):
                        await proc.communicate()
                    raise LLMError(
                        f"{self.name} ({self._tool.binary}) timed out after {self.timeout}s."
                    ) from exc

                stdout_text = stdout_b.decode("utf-8", errors="replace")
                stderr_text = stderr_b.decode("utf-8", errors="replace")

                if proc.returncode != 0:
                    tail = stderr_text.strip()[-STDERR_TAIL_CHARS:]
                    detail = f": {tail}" if tail else ""
                    raise _TransientCLIError(
                        f"{self.name} ({self._tool.binary}) exited with status "
                        f"{proc.returncode}{detail}"
                    )

                if output_file is not None and output_file.is_file():
                    file_text = output_file.read_text(encoding="utf-8", errors="replace")
                    if file_text.strip():
                        return file_text

                return stdout_text

    async def generate(self, *, system: str, user: str, schema: type[T]) -> T:
        """Invoke the configured CLI and parse its reply into `schema` (with one retry)."""
        base_prompt = _build_prompt(system, user, schema)
        prompt = base_prompt
        last_error: str = ""

        for attempt in range(2):
            raw_reply = await self._invoke(prompt)
            try:
                json_text = extract_json_object(raw_reply)
                return schema.model_validate_json(json_text)
            except (ValueError, ValidationError) as exc:
                last_error = str(exc)
                if attempt == 0:
                    prompt = (
                        f"{base_prompt}\n\n"
                        "Your previous reply could not be parsed or failed schema validation:\n"
                        f"{last_error}\n\n"
                        "Return ONLY one valid JSON object matching the JSON Schema above."
                    )

        raise LLMError(
            f"{self.name} ({self._tool.binary}) returned invalid structured output "
            f"after retry: {last_error}"
        )
