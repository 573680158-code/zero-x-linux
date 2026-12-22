#!/usr/bin/env bash
# package.sh — 打包为可发布的 tar.gz 并生成 sha256
# 用法: bash package.sh [版本号] [--with-bundle|--no-bundle]
#   默认：工具目录里有 memory-bundle/ 就一起打进去（私人记忆包只用于本机/虚机安装）
#   --no-bundle：排除 memory-bundle/（用于公开 Release，避免泄露个人记忆）
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
VER="$(tr -d ' \r\n' < VERSION)"
WITH_BUNDLE="auto"
for a in "$@"; do
  case "$a" in
    --no-bundle) WITH_BUNDLE="no" ;;
    --with-bundle) WITH_BUNDLE="yes" ;;
    *) VER="$a" ;;
  esac
done
NAME="zerox-linux-v${VER}"
OUT="dist"
mkdir -p "$OUT"
STAGE="$(mktemp -d)"
trap 'python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" "$STAGE" 2>/dev/null || true' EXIT
mkdir -p "$STAGE/$NAME"
cp -a zerox zerox.py zerox-gui.py install.sh package.sh README.md LICENSE .gitattributes .gitignore prompts assets "$STAGE/$NAME/"
if [ "$WITH_BUNDLE" != "no" ] && [ -f memory-bundle/manifest.json ]; then
  cp -a memory-bundle "$STAGE/$NAME/"
  echo "[package] 已包含 memory-bundle（全部记忆）"
elif [ "$WITH_BUNDLE" = "yes" ]; then
  echo "[package] [错误] 指定了 --with-bundle，但找不到 memory-bundle/manifest.json" >&2
  exit 1
else
  echo "[package] 未包含 memory-bundle（公开版；安装后可用 export-memory 生成自己的记忆包）"
fi
chmod +x "$STAGE/$NAME/zerox" "$STAGE/$NAME/zerox.py" "$STAGE/$NAME/zerox-gui.py" "$STAGE/$NAME/install.sh" "$STAGE/$NAME/package.sh"
tar -czf "$OUT/$NAME.tar.gz" -C "$STAGE" "$NAME"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
else
  (cd "$OUT" && shasum -a 256 "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
fi
echo "[package] $OUT/$NAME.tar.gz"
cat "$OUT/$NAME.tar.gz.sha256"
