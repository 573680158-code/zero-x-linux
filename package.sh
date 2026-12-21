#!/usr/bin/env bash
# package.sh — 打包为可发布的 tar.gz 并生成 sha256
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
VER="${1:-$(tr -d ' \r\n' < VERSION)}"
NAME="zerox-linux-v${VER}"
OUT="dist"
mkdir -p "$OUT"
STAGE="$(mktemp -d)"
trap 'python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" "$STAGE" 2>/dev/null || true' EXIT
mkdir -p "$STAGE/$NAME"
cp -a zerox zerox.py zerox-gui.py install.sh package.sh README.md LICENSE .gitattributes .gitignore prompts assets "$STAGE/$NAME/"
chmod +x "$STAGE/$NAME/zerox" "$STAGE/$NAME/zerox.py" "$STAGE/$NAME/zerox-gui.py" "$STAGE/$NAME/install.sh" "$STAGE/$NAME/package.sh"
tar -czf "$OUT/$NAME.tar.gz" -C "$STAGE" "$NAME"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
else
  (cd "$OUT" && shasum -a 256 "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
fi
echo "[package] $OUT/$NAME.tar.gz"
cat "$OUT/$NAME.tar.gz.sha256"
