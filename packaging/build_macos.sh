#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -d ".venv" ]; then
    python3 -m venv .venv
fi

.venv/bin/pip install -q -e ".[desktop]"
.venv/bin/python packaging/make_icons.py
.venv/bin/pyinstaller packaging/aims.spec --noconfirm --clean

ARCH="$(uname -m)"
ZIP_PATH="dist/AIMS-macos-${ARCH}.zip"
rm -f "$ZIP_PATH"
ditto -c -k --keepParent "dist/AIMS.app" "$ZIP_PATH"

echo ""
echo "Built: dist/AIMS.app"
echo "Archive: ${ZIP_PATH}"
echo ""
echo "Note: This macOS app bundle is unsigned."
echo "  - First launch: right-click AIMS.app and choose Open."
echo "  - For distribution without Gatekeeper prompts, sign and notarize with an Apple Developer ID."
