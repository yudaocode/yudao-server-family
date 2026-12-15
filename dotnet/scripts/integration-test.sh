#!/usr/bin/env bash
# 真库集成测试：启动本轮专用的 MySQL 8.4（TESTDB_DB_KIND=postgresql 时为 PostgreSQL 17）与 Redis 7（随机端口、随机库名与凭据，见 testdb.sh），
# 以 YUDAO_IT_DATABASE_URL、YUDAO_IT_REDIS_URL 运行 tests/Yudao.IntegrationTests，结束后只删除本轮容器。
# 用法：[TESTDB_DB_KIND=postgresql] scripts/integration-test.sh [传给 dotnet test 的其它参数]
# 运行目录：dotnet/artifacts/integration/<时间戳>-<随机>（已忽略，每轮唯一），可用 YUDAO_IT_RUN_DIR 覆盖（相对路径按当前目录解析）。
# 目录里有 versions.txt、test.log、容器日志，以及测试写下的 evidence.log（AdminSeed.Evidence，追加写入）与 codegen-date/、codegen-num/
# （预览不一致时）；运行目录以绝对路径经 YUDAO_IT_RUN_DIR 传给测试进程，结束时打印实际位置与其中的证据文件。
# 重复使用同一个显式目录时，开始前把目录里已有的文件整体移进 prior-<时间戳>-<随机>/（保留旧证据，不删除），所以结束时列出的顶层文件都是本轮写下的。
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
dotnet_dir="$(cd -- "$script_dir/.." && pwd)"
source "$script_dir/testdb.sh"

if [[ -n "${YUDAO_IT_RUN_DIR:-}" ]]; then
  run_dir="$YUDAO_IT_RUN_DIR"
  mkdir -p "$run_dir"
else
  # 每轮唯一：时间戳加随机后缀，mkdir 不带 -p，同秒并发也不会共用目录、库配置与日志
  mkdir -p "$dotnet_dir/artifacts/integration"
  run_dir="$dotnet_dir/artifacts/integration/$(date +%Y%m%d-%H%M%S)-$(testdb_rand_hex 4)"
  mkdir "$run_dir"
fi
# 测试运行器会切换工作目录，传给测试进程的必须是绝对路径
run_dir="$(cd -- "$run_dir" && pwd)"
chmod 700 "$run_dir"

# 显式目录里已有上一轮的文件时整体移走：evidence.log 是追加写入，留在原处会把旧证据混进本轮
prior=""
for entry in "$run_dir"/* "$run_dir"/.[!.]*; do
  [[ -e "$entry" || -L "$entry" ]] || continue
  case "$(basename -- "$entry")" in
    prior-*) continue ;;
  esac
  if [[ -z "$prior" ]]; then
    prior="$run_dir/prior-$(date +%Y%m%d-%H%M%S)-$(testdb_rand_hex 4)"
    mkdir "$prior"
  fi
  mv -- "$entry" "$prior/"
done
[[ -z "$prior" ]] || echo "[integration] 运行目录里已有的文件移到 ${prior}（上一轮的证据，不算本轮）"

finish() {
  local status=$?
  testdb_stop
  local files=()
  local name
  for name in versions.txt test.log evidence.log codegen-date codegen-num; do
    [[ -e "$run_dir/$name" ]] && files+=("$name")
  done
  echo "[integration] 运行目录 $run_dir"
  echo "[integration] 证据文件：${files[*]:-无}"
  [[ -e "$run_dir/evidence.log" ]] || echo "[integration] 本轮没有生成 evidence.log（没有用例调用 AdminSeed.Evidence，或测试没有运行到那里）"
  exit "$status"
}
trap finish EXIT

testdb_start "$run_dir" dotnet-it
{
  echo "Database: $TESTDB_DB_VERSION"
  echo "Redis: $TESTDB_REDIS_VERSION"
} | tee "$run_dir/versions.txt"

cd -- "$dotnet_dir"
YUDAO_IT_RUN_DIR="$run_dir" YUDAO_IT_DATABASE_URL="$TESTDB_DATABASE_URL" YUDAO_IT_REDIS_URL="$TESTDB_REDIS_URL" \
  scripts/dotnet.sh test --project tests/Yudao.IntegrationTests "$@" 2>&1 | tee "$run_dir/test.log"
