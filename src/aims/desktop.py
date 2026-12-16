"""Native desktop wrapper for A.I. Medical Scientist using pywebview + local FastAPI."""

from __future__ import annotations

import contextlib
import multiprocessing
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import uvicorn

_EXTERNAL_LINK_JS = """
(function () {
    if (window.__aimsExternalLinkHooked) {
        return;
    }
    window.__aimsExternalLinkHooked = true;
    document.addEventListener(
        "click",
        function (event) {
            var target = event.target;
            while (target && target.tagName !== "A") {
                target = target.parentElement;
            }
            if (!target || !target.href) {
                return;
            }
            try {
                var parsed = new URL(target.href, window.location.href);
                if (
                    (parsed.protocol === "http:" || parsed.protocol === "https:") &&
                    parsed.hostname !== "127.0.0.1" &&
                    parsed.hostname !== "localhost"
                ) {
                    if (
                        window.pywebview &&
                        window.pywebview.api &&
                        typeof window.pywebview.api.open_external === "function"
                    ) {
                        event.preventDefault();
                        window.pywebview.api.open_external(parsed.href);
                    }
                }
            } catch (_err) {
                // Ignore malformed URLs
            }
        },
        true
    );
})();
"""


def user_data_dir() -> Path:
    """Return the platform-appropriate AIMS user data directory, creating it if needed."""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "AIMS"
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) / "AIMS" if appdata else Path.home() / "AppData" / "Roaming" / "AIMS"
    else:
        base = Path.home() / ".local" / "share" / "aims"

    base.mkdir(parents=True, exist_ok=True)
    return base


def find_free_port(preferred: int = 8787) -> int:
    """Return `preferred` if available on 127.0.0.1, otherwise an OS-assigned free port."""
    if preferred > 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", preferred))
                return int(sock.getsockname()[1])
            except OSError:
                pass

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _extra_path_entries() -> list[str]:
    """Return common CLI tool directories that GUI apps typically do not inherit."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return [str(Path(appdata) / "npm")]
        return [str(Path.home() / "AppData" / "Roaming" / "npm")]

    return [
        str(Path.home() / ".local" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ]


def prepare_environment() -> Path | None:
    """Configure data/cache dirs, cwd, and PATH when running frozen or with AIMS_DESKTOP=1."""
    is_frozen = bool(getattr(sys, "frozen", False))
    is_desktop_env = os.environ.get("AIMS_DESKTOP", "").strip() == "1"
    if not (is_frozen or is_desktop_env):
        return None

    data_root = user_data_dir()
    default_data_dir = data_root / "data"
    default_cache_dir = default_data_dir / "cache"

    if not os.environ.get("AIMS_DATA_DIR"):
        os.environ["AIMS_DATA_DIR"] = str(default_data_dir)
    if not os.environ.get("AIMS_CACHE_DIR"):
        os.environ["AIMS_CACHE_DIR"] = str(default_cache_dir)

    os.chdir(data_root)

    current_path = os.environ.get("PATH", "")
    existing_parts = [part for part in current_path.split(os.pathsep) if part]
    prepend_parts = [entry for entry in _extra_path_entries() if entry not in existing_parts]
    if prepend_parts:
        os.environ["PATH"] = os.pathsep.join(prepend_parts + existing_parts)

    return data_root


class _DesktopAPI:
    """JavaScript bridge exposed to the pywebview window."""

    def open_external(self, url: str) -> bool:
        """Open a validated external HTTP(S) URL in the user's default browser."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return False
        if parsed.hostname in {"127.0.0.1", "localhost"}:
            return False
        return bool(webbrowser.open(url))


class ServerThread:
    """Run a FastAPI/ASGI app with Uvicorn inside a daemon background thread."""

    def __init__(self, app: Any, host: str = "127.0.0.1", port: int = 8787) -> None:
        self.host = host
        self.port = port
        self._config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level="warning",
        )
        self._server = uvicorn.Server(self._config)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._error: BaseException | None = None
        self._thread = threading.Thread(
            target=self._run,
            name="aims-desktop-server",
            daemon=True,
        )

    @property
    def url(self) -> str:
        """Return the base HTTP URL for the local server."""
        return f"http://{self.host}:{self.port}"

    def _run(self) -> None:
        try:
            self._server.run()
        except BaseException as exc:  # pragma: no cover - defensive
            self._error = exc

    def start(self) -> None:
        """Start the background Uvicorn server thread."""
        self._thread.start()

    def wait_ready(self, timeout: float = 20.0) -> None:
        """Wait until the server accepts TCP connections or raise RuntimeError."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._error is not None:
                raise RuntimeError(
                    f"Local AIMS server failed to start: {self._error}"
                ) from self._error
            if not self._thread.is_alive():
                raise RuntimeError("Local AIMS server exited before becoming ready.")
            try:
                with socket.create_connection((self.host, self.port), timeout=0.25):
                    return
            except OSError:
                time.sleep(0.05)

        raise RuntimeError(
            f"Timed out after {timeout:.1f}s waiting for local AIMS server on {self.url}."
        )

    def stop(self, timeout: float = 5.0) -> None:
        """Signal the Uvicorn server to exit and wait for the thread to finish."""
        self._server.should_exit = True
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)


def run_desktop(*, debug: bool = False) -> int:
    """Start the local FastAPI backend and open the native pywebview desktop window."""
    try:
        import webview
    except ImportError:
        print(
            'pywebview is required for the AIMS desktop app. Install it with: pip install "aims[desktop]"',
            file=sys.stderr,
        )
        return 1

    prepare_environment()

    from aims.web.app import create_app

    fastapi_app = create_app()
    port = find_free_port()
    server = ServerThread(fastapi_app, host="127.0.0.1", port=port)
    server.start()

    try:
        server.wait_ready(timeout=20.0)

        if hasattr(webview, "settings") and isinstance(webview.settings, dict):
            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

        api = _DesktopAPI()
        window = webview.create_window(
            "A.I. Medical Scientist",
            server.url,
            width=1360,
            height=900,
            min_size=(960, 640),
            js_api=api,
        )

        if window is not None and hasattr(window, "events") and hasattr(window.events, "loaded"):

            def _on_loaded() -> None:
                # run_js, not evaluate_js: the latter wraps code in eval(), which the CSP blocks.
                with contextlib.suppress(Exception):
                    _run_js(window, _EXTERNAL_LINK_JS)

            window.events.loaded += _on_loaded

        tour_file = os.environ.get("AIMS_TOUR_FILE")
        if tour_file and window is not None:
            webview.start(_run_tour, (window, Path(tour_file)), debug=debug)
        else:
            webview.start(debug=debug)
    finally:
        server.stop()

    return 0


def _run_js(window: Any, code: str) -> None:
    """Run JavaScript in the page without eval() (which the app's CSP forbids)."""
    runner = getattr(window, "run_js", None)
    if callable(runner):
        runner(code)
    else:  # very old pywebview
        window.evaluate_js(code)


def _run_tour(window: Any, tour_file: Path) -> None:
    """Play a scripted tour in the window (developer aid for recording demo videos).

    Enabled only when ``AIMS_TOUR_FILE`` points at a JSON list of steps, each one of
    ``{"wait": seconds}``, ``{"js": "code"}``, ``{"wait_for_url": "substring", "timeout": s}``
    or ``{"mark": "label"}`` (appends ``label <unix time>`` to ``AIMS_TOUR_LOG``).
    """
    import json
    import time

    log_path = os.environ.get("AIMS_TOUR_LOG")

    def _mark(label: str) -> None:
        if log_path:
            with contextlib.suppress(OSError), open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{label} {time.time():.2f}\n")

    try:
        steps = json.loads(tour_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    _mark("start")
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict):
            continue
        with contextlib.suppress(Exception):
            if "wait" in step:
                time.sleep(float(step["wait"]))
            elif "js" in step:
                _run_js(window, str(step["js"]))
            elif "wait_for_url" in step:
                deadline = time.time() + float(step.get("timeout", 60))
                while time.time() < deadline:
                    if str(step["wait_for_url"]) in (window.get_current_url() or ""):
                        break
                    time.sleep(0.5)
            elif "mark" in step:
                _mark(str(step["mark"]))
    _mark("end")


def main() -> None:
    """Entry point for frozen PyInstaller desktop bundles."""
    multiprocessing.freeze_support()
    raise SystemExit(run_desktop())


if __name__ == "__main__":
    main()
