#!/usr/bin/env bash
# install.sh — 把 ZERO-X Linux 版安装到 ~/.local/share/zero-x，注入当前 WorkBuddy 配置目录，并创建桌面图标
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${ZEROX_HOME:-$HOME/.local/share/zero-x}"
BIN="${HOME}/.local/bin"

mkdir -p "$DEST" "$BIN"
if [ "$SRC" != "$DEST" ]; then
  rm -rf "${DEST}.new"
  mkdir -p "${DEST}.new"
  cp -a "$SRC/." "${DEST}.new/"
  rm -rf "$DEST"
  mv "${DEST}.new" "$DEST"
fi
chmod +x "$DEST/zerox" "$DEST/zerox.py" "$DEST/zerox-gui.py" "$DEST/install.sh" 2>/dev/null || true
ln -sf "$DEST/zerox" "$BIN/zerox"
export PATH="$BIN:$PATH"
echo "[install] 已安装到 $DEST"
echo "[install] 命令入口: $BIN/zerox  (如不在 PATH: export PATH=\"\$HOME/.local/bin:\$PATH\")"

# 桌面图标 + 应用菜单（图形界面一键使用）
"$DEST/zerox" shortcut || echo "[install] 桌面图标创建失败（可稍后在图形界面或 zerox shortcut 重试）"

exec "$DEST/zerox" install "$@"
