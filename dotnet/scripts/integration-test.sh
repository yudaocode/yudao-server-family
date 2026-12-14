#!/usr/bin/env bash
# 真库集成测试：启动本轮专用的 MySQL 8.4（TESTDB_DB_KIND=postgresql 时为 PostgreSQL 17）与 Redis 7（随机端口、随机库名与凭据，见 testdb.sh），
# 以 YUDAO_IT_DATABASE_URL、YUDAO_IT_REDIS_URL 运行 tests/Yudao.IntegrationTests，结束后只删除本轮容器。
# 用法：[TESTDB_DB_KIND=postgresql] scripts/integration-test.sh [传给 dotnet test 的其它参数]
# 运行目录（日志、容器日志）：dotnet/artifacts/integration/<时间戳>-<随机>（已忽略，每轮唯一），可用 YUDAO_IT_RUN_DIR 覆盖。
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
chmod 700 "$run_dir"
trap testdb_stop EXIT

testdb_start "$run_dir" dotnet-it
{
  echo "Database: $TESTDB_DB_VERSION"
  echo "Redis: $TESTDB_REDIS_VERSION"
} | tee "$run_dir/versions.txt"

cd -- "$dotnet_dir"
YUDAO_IT_DATABASE_URL="$TESTDB_DATABASE_URL" YUDAO_IT_REDIS_URL="$TESTDB_REDIS_URL" \
  scripts/dotnet.sh test --project tests/Yudao.IntegrationTests "$@" 2>&1 | tee "$run_dir/test.log"
exit "${PIPESTATUS[0]}"
