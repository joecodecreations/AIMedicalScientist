# AIMS Desktop Packaging

A.I. Medical Scientist (AIMS) can run as a native desktop application on macOS (WKWebView) and Windows (WebView2) using `pywebview` and a local `127.0.0.1` FastAPI backend, packaged with PyInstaller.

## Run from Source

```bash
pip install -e ".[desktop]"
aims app
```

Pass `--debug` to open WebView developer tools:

```bash
aims app --debug
```

## Build Standalone Bundles

### macOS

Run on macOS (arm64 or x86_64):

```bash
bash packaging/build_macos.sh
```

Outputs:
- `dist/AIMS.app`
- `dist/AIMS-macos-<arch>.zip`

### Windows

Windows builds must be created on a Windows machine or via the GitHub Actions workflow (`.github/workflows/desktop.yml`).

Run on Windows in PowerShell:

```powershell
.\packaging\build_windows.ps1
```

Outputs:
- `dist\AIMS\AIMS.exe`
- `dist\AIMS-windows-x64.zip`

> **WebView2 Runtime:** Windows builds require the Microsoft Edge WebView2 Runtime, which is preinstalled on Windows 11 and available from Microsoft for Windows 10.

## User Data Directory

When running as a packaged desktop app (or with `AIMS_DESKTOP=1`), AIMS stores saved reports, HTTP cache, and optional `.env` configuration in the platform user data directory:

- **macOS:** `~/Library/Application Support/AIMS`
- **Windows:** `%APPDATA%\AIMS`
- **Linux:** `~/.local/share/aims`

Unless `AIMS_DATA_DIR` or `AIMS_CACHE_DIR` are already set in the environment, AIMS defaults them to `<user_data_dir>/data` and `<user_data_dir>/data/cache` and changes its working directory to `<user_data_dir>` so a `.env` file placed there is loaded automatically.

## Unsigned App Notice

The local build scripts and GitHub Actions workflow produce **unsigned** bundles:

- **macOS:** On first launch, right-click `AIMS.app` and click **Open** (or allow it in *System Settings → Privacy & Security*). For public distribution without Gatekeeper warnings, sign and notarize the bundle with an Apple Developer ID.
- **Windows:** Windows SmartScreen may show a warning on first launch; click **More info → Run anyway**, or sign `AIMS.exe` with an Authenticode certificate.
