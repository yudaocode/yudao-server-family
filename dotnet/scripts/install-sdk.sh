#!/usr/bin/env bash
# 把 global.json 锁定的 .NET SDK 安装到 dotnet/.dotnet（只装在本目录，不改全局配置）。
set -euo pipefail

DOTNET_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["sdk"]["version"])' "$DOTNET_DIR/global.json")"
INSTALL_DIR="$DOTNET_DIR/.dotnet"

if [[ -x "$INSTALL_DIR/dotnet" ]] && "$INSTALL_DIR/dotnet" --list-sdks | grep -q "^$VERSION "; then
  echo "SDK $VERSION 已安装在 $INSTALL_DIR"
  exit 0
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
curl -fsSL -o "$WORK_DIR/dotnet-install.sh" https://dot.net/v1/dotnet-install.sh
bash "$WORK_DIR/dotnet-install.sh" --version "$VERSION" --install-dir "$INSTALL_DIR" --no-path
"$INSTALL_DIR/dotnet" --list-sdks
