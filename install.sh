#!/bin/sh
# 朝花夕拾 CLI 安装脚本：把 zhs 下载到 ~/.local/bin。
set -eu

REPO="${ZHS_REPO:-lostbird1994-debug/collection-cli}"
REF="${ZHS_REF:-main}"
DEST_DIR="${ZHS_INSTALL_DIR:-$HOME/.local/bin}"
URL="https://raw.githubusercontent.com/$REPO/$REF/zhs.py"

if ! command -v python3 >/dev/null 2>&1; then
  echo "错误：需要 python3（macOS 自带或从 python.org 安装）。" >&2
  exit 1
fi

mkdir -p "$DEST_DIR"
TMP="$(mktemp)"
if ! curl -fsSL "$URL" -o "$TMP"; then
  echo "错误：下载失败：$URL" >&2
  rm -f "$TMP"
  exit 1
fi
chmod +x "$TMP"
mv "$TMP" "$DEST_DIR/zhs"

echo "已安装：$DEST_DIR/zhs（$("$DEST_DIR/zhs" --version 2>/dev/null || echo '版本未知')）"

case ":$PATH:" in
  *":$DEST_DIR:"*) ;;
  *)
    echo "提示：$DEST_DIR 不在 PATH 里。把下面这行加到 ~/.zshrc 后重开终端："
    echo "  export PATH=\"$DEST_DIR:\$PATH\""
    ;;
esac
