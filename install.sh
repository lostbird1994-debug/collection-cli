#!/bin/sh
# 朝花夕拾 CLI 安装脚本：下载 zhs 到 ~/.local/bin。
# 优先走 GitHub 仓库压缩包（国内比 raw.githubusercontent.com 更易连通），失败再试 raw。
set -eu

REPO="${ZHS_REPO:-lostbird1994-debug/collection-cli}"
REF="${ZHS_REF:-main}"
DEST_DIR="${ZHS_INSTALL_DIR:-$HOME/.local/bin}"
ARCHIVE_URL="https://codeload.github.com/$REPO/tar.gz/refs/heads/$REF"
RAW_URL="https://raw.githubusercontent.com/$REPO/$REF/zhs.py"

if ! command -v python3 >/dev/null 2>&1; then
  echo "错误：需要 python3（macOS 自带或从 python.org 安装）。" >&2
  exit 1
fi

mkdir -p "$DEST_DIR"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
TARGET="$DEST_DIR/zhs"

fetch_archive() {
  curl -fsSL --max-time 60 "$ARCHIVE_URL" | tar -xz -C "$TMP_DIR" 2>/dev/null || return 1
  SRC="$(find "$TMP_DIR" -maxdepth 2 -name zhs.py -type f | head -n 1)"
  [ -n "$SRC" ] || return 1
  cp "$SRC" "$TARGET"
}

fetch_raw() {
  curl -fsSL --max-time 60 "$RAW_URL" -o "$TARGET"
}

if ! fetch_archive && ! fetch_raw; then
  echo "错误：下载失败，请检查网络或代理后重试。" >&2
  exit 1
fi

chmod +x "$TARGET"
echo "已安装：${TARGET}（$("$TARGET" --version 2>/dev/null || echo '版本未知')）"

case ":$PATH:" in
  *":$DEST_DIR:"*) ;;
  *)
    echo "提示：$DEST_DIR 不在 PATH 里。把下面这行加到 ~/.zshrc 后重开终端："
    echo "  export PATH=\"$DEST_DIR:\$PATH\""
    ;;
esac
