#!/bin/bash
# Build Adaptive-RAG.app from the local fork checkout as a native macOS window app.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC_DIR="$(cd "$HERE/.." && pwd)"
APP="$HERE/Adaptive-RAG.app"
ELECTRON_DIR="$HERE/electron"
OUT="$HERE/.build-native"
RUNTIME="$HERE/runtime"

"$HERE/stop.command" >/dev/null 2>&1 || true

if [ ! -d "$SRC_DIR/app" ] || [ ! -x "$RUNTIME/bin/python" ]; then
  echo "缺少源码或 Python 运行时。请先在 desktop/ 下创建 runtime（见 README「桌面端」）。" >&2
  exit 1
fi

if [ ! -d "$SRC_DIR/frontend/dist" ]; then
  echo "未找到 frontend/dist，请先执行 cd frontend && npm install && npm run build。" >&2
  exit 1
fi

mkdir -p "$OUT"
STAGE="$OUT/src-staging"
rm -rf "$STAGE"
rsync -a --exclude '.git' --exclude 'node_modules' --exclude '__pycache__' --exclude 'desktop' --exclude '*.app' --exclude '.build-native' "$SRC_DIR/" "$STAGE/"

python3 "$HERE/patches/refund_skill_fix.py" "$STAGE"
python3 "$HERE/patches/confirmation_flow.py" "$STAGE"
python3 "$HERE/patches/no_thinking.py" "$STAGE"

(
  cd "$ELECTRON_DIR"
  npm install
  node pack.js
)

NEW_APP="$OUT/AdaptiveRAGNative-darwin-arm64/AdaptiveRAGNative.app"
if [ ! -d "$NEW_APP" ]; then
  echo "Electron 打包失败，找不到 $NEW_APP" >&2
  exit 1
fi

DEST="$NEW_APP/Contents/Resources/adaptive-rag"
mkdir -p "$DEST"
rsync -a "$RUNTIME/" "$DEST/runtime/"
rsync -a "$STAGE/" "$DEST/app/"
mkdir -p "$DEST/knowledge-seed"
rsync -a "$STAGE/knowledge/" "$DEST/knowledge-seed/"
if [ -f "$SRC_DIR/.env.example" ]; then
  cp "$SRC_DIR/.env.example" "$DEST/default.env"
fi

python3 - "$NEW_APP/Contents/Info.plist" <<'PY'
import plistlib, sys
p = sys.argv[1]
with open(p, "rb") as f:
    d = plistlib.load(f)
d["CFBundleName"] = "AdaptiveRAGNative"
d["CFBundleDisplayName"] = "Adaptive-RAG"
d["CFBundleIdentifier"] = "local.adaptive-rag.desktop"
with open(p, "wb") as f:
    plistlib.dump(d, f)
PY

TS="$(date +%s)"
if [ -d "$APP" ]; then
  mv "$APP" "/tmp/Adaptive-RAG-app-backup-$TS"
  echo "旧 app 已备份到 /tmp/Adaptive-RAG-app-backup-$TS"
fi
mv "$NEW_APP" "$APP"

{
  echo "built_at=$(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "mode=electron-native-window"
  echo "source=adaptive-rag@$(git -C "$SRC_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
} > "$APP/Contents/Resources/adaptive-rag/build-info.txt"

echo "构建完成：$APP"
