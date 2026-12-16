"""Unit tests for the AIMS native desktop wrapper (headless / no GUI)."""

from __future__ import annotations

import builtins
import os
import socket
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from aims import desktop
from aims.config import Settings
from aims.web.app import create_app


def test_user_data_dir_macos(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    result = desktop.user_data_dir()
    expected = tmp_path / "Library" / "Application Support" / "AIMS"
    assert result == expected
    assert result.is_dir()


def test_user_data_dir_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    appdata = tmp_path / "Roaming"
    monkeypatch.setenv("APPDATA", str(appdata))

    result = desktop.user_data_dir()
    expected = appdata / "AIMS"
    assert result == expected
    assert result.is_dir()


def test_user_data_dir_linux(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    result = desktop.user_data_dir()
    expected = tmp_path / ".local" / "share" / "aims"
    assert result == expected
    assert result.is_dir()


def test_find_free_port_falls_back_when_preferred_taken() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        taken_port = occupied.getsockname()[1]

        chosen = desktop.find_free_port(preferred=taken_port)
        assert chosen != taken_port
        assert 1 <= chosen <= 65535


def test_prepare_environment_noop_when_not_desktop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delenv("AIMS_DESKTOP", raising=False)
    monkeypatch.delenv("AIMS_DATA_DIR", raising=False)
    monkeypatch.delenv("AIMS_CACHE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    result = desktop.prepare_environment()
    assert result is None
    assert "AIMS_DATA_DIR" not in os.environ
    assert "AIMS_CACHE_DIR" not in os.environ
    assert Path.cwd() == tmp_path


def test_prepare_environment_sets_only_unset_vars(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_root = tmp_path / "aims_user_data"
    fake_root.mkdir()
    monkeypatch.setattr(desktop, "user_data_dir", lambda: fake_root)
    monkeypatch.setenv("AIMS_DESKTOP", "1")
    monkeypatch.delattr(sys, "frozen", raising=False)

    custom_data = str(tmp_path / "custom_data")
    monkeypatch.setenv("AIMS_DATA_DIR", custom_data)
    monkeypatch.delenv("AIMS_CACHE_DIR", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin")

    orig_cwd = Path.cwd()
    try:
        result = desktop.prepare_environment()
        assert result == fake_root
        # Existing AIMS_DATA_DIR is preserved; unset AIMS_CACHE_DIR is populated.
        assert os.environ["AIMS_DATA_DIR"] == custom_data
        assert os.environ["AIMS_CACHE_DIR"] == str(fake_root / "data" / "cache")
        assert Path.cwd().resolve() == fake_root.resolve()
        path_entries = os.environ["PATH"].split(os.pathsep)
        assert "/usr/bin" in path_entries
        assert len(path_entries) > 1
    finally:
        os.chdir(orig_cwd)


def test_server_thread_serves_root_and_stops(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
    )
    app = create_app(settings)
    port = desktop.find_free_port(preferred=0)
    server = desktop.ServerThread(app, host="127.0.0.1", port=port)
    server.start()
    try:
        server.wait_ready(timeout=15.0)
        response = httpx.get(f"{server.url}/", timeout=5.0)
        assert response.status_code == 200
        assert "A.I. Medical Scientist" in response.text
    finally:
        server.stop(timeout=5.0)

    assert not server._thread.is_alive()


def test_run_desktop_missing_webview(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delitem(sys.modules, "webview", raising=False)
    real_import = builtins.__import__

    def _blocked_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "webview":
            raise ImportError("No module named 'webview'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_import)

    code = desktop.run_desktop()
    captured = capsys.readouterr()
    assert code == 1
    assert 'pip install "aims[desktop]"' in captured.err
