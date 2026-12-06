#!/usr/bin/env bash
# 用 dotnet/.dotnet 里的 SDK 执行 dotnet 命令；CLI 家目录与 NuGet 包缓存都放在 dotnet/ 下，不写用户全局目录。
# 用法：dotnet/scripts/dotnet.sh build -warnaserror
set -euo pipefail

DOTNET_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
[[ -x "$DOTNET_DIR/.dotnet/dotnet" ]] || { echo "缺少本目录 SDK，先运行 dotnet/scripts/install-sdk.sh" >&2; exit 1; }

export DOTNET_ROOT="$DOTNET_DIR/.dotnet"
export DOTNET_CLI_HOME="$DOTNET_DIR/.dotnet-home"
export NUGET_PACKAGES="$DOTNET_DIR/.nuget/packages"
export DOTNET_CLI_TELEMETRY_OPTOUT=1
export DOTNET_NOLOGO=1
export DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
export DOTNET_GENERATE_ASPNET_CERTIFICATE=false
export DOTNET_MULTILEVEL_LOOKUP=0
export PATH="$DOTNET_ROOT:$PATH"

exec "$DOTNET_ROOT/dotnet" "$@"
