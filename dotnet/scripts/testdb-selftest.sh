#!/usr/bin/env bash
# testdb.sh 中 PostgreSQL 导入核对、OceanBase 登录名的自测（不启动容器）：用替身 testdb_db_query 按场景返回 psql 输出，核对缺文件、空文件、空结果、
# 核对行格式不对、序列落后、令牌序列核对失败时明确失败，正常初始化的输出与复跑通过。
# 用法：scripts/testdb-selftest.sh
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=testdb.sh
source "$script_dir/testdb.sh"

work="$(mktemp -d)"
# macOS 自带 bash 3.2 在 set -u 中断时 EXIT trap 里的 $? 为 0：没走到末尾的「全部通过」一律按失败退出
finished=0
trap 'rm -rf -- "$work"; [[ "$finished" == 1 ]] || exit 1' EXIT
printf 'SELECT 1;\n' >"$work/ok.sql"
: >"$work/empty.sql"
printf ' \n\t\n' >"$work/blank.sql"

# 替身（在命令替换的子 shell 里执行，按查询内容区分）：令牌序列核对返回 TOKEN_OUTPUT，其余（执行脚本）返回 SEQ_OUTPUT；
# QUERY_FAIL=1 时一律失败
testdb_db_query() {
  if [[ "${QUERY_FAIL:-0}" == 1 ]]; then
    return 1
  fi
  if [[ "$1" == *"FROM system_oauth2_access_token_seq s"* ]]; then
    printf '%s' "$TOKEN_OUTPUT"
  else
    printf '%s' "$SEQ_OUTPUT"
  fi
}

failures=0
# expect <ok|fail> <说明> <SQL 文件> <脚本输出> <令牌核对输出>
expect() {
  local want="$1" name="$2"
  TESTDB_PG_AFTER_IMPORT_SQL="$3" SEQ_OUTPUT="$4" TOKEN_OUTPUT="$5"
  local got=ok
  testdb_pg_after_import 2>"$work/log" || got=fail
  if [[ "$got" == "$want" ]]; then
    printf 'ok    %s\n' "$name"
  else
    printf 'FAIL  %s：期望 %s，实得 %s（%s）\n' "$name" "$want" "$got" "$(tr '\n' ' ' <"$work/log")"
    failures=$((failures + 1))
  fi
}

normal=$'DO\nDO\n172|t|166|172'
expect ok "正常初始化（172|t|166|172）" "$work/ok.sql" "$normal" t
[[ "$TESTDB_PG_SEQ_STATE" == "172|t|166|172" ]] || { echo "FAIL  核对行 $TESTDB_PG_SEQ_STATE"; failures=$((failures + 1)); }
expect ok "复跑同一输出" "$work/ok.sql" "$normal" t
expect ok "已有业务数据、序列已领先（200|t|180|172）" "$work/ok.sql" $'DO\nDO\n200|t|180|172' t
expect ok "未调用但已领先（173|f|166|172）" "$work/ok.sql" $'DO\nDO\n173|f|166|172' t
expect fail "缺文件" "$work/missing.sql" "$normal" t
expect fail "空文件" "$work/empty.sql" "$normal" t
expect fail "只有空白的文件" "$work/blank.sql" "$normal" t
expect fail "空结果" "$work/ok.sql" "" t
expect fail "只有 DO 标签" "$work/ok.sql" $'DO\nDO' t
expect fail "原样导入未推进（167|f|166|172）" "$work/ok.sql" $'DO\nDO\n167|f|166|172' t
expect fail "下一次取号等于已用编号（171|t|166|172）" "$work/ok.sql" $'DO\nDO\n171|t|166|172' t
expect fail "令牌序列落后" "$work/ok.sql" "$normal" f
expect fail "令牌核对为空" "$work/ok.sql" "$normal" ""
QUERY_FAIL=1 expect fail "psql 失败" "$work/ok.sql" "$normal" t

# 执行共享的 OceanBase 初始化逻辑，仅替换 Docker 调用，检查传给 E2E 与服务的两种用户名形式。
(
  TESTDB_DB_KIND=oceanbase
  source "$script_dir/testdb.sh"
  testdb_docker() {
    case "$1" in
      version|run) echo mock ;;
      port) echo '127.0.0.1:12345' ;;
      exec)
        case "$*" in
          *"redis-cli ping") echo PONG ;;
          *"redis-cli info server") echo redis_version:mock ;;
        esac ;;
      *) return 1 ;;
    esac
  }
  testdb_start "$work" selftest
  [[ "$TESTDB_DB_USER" == u_*@test ]] || { echo "FAIL  OceanBase 登录名缺少租户"; exit 1; }
  [[ "$TESTDB_DATABASE_URL" == "mysql://${TESTDB_DB_USER%@test}%40test:"* ]] || { echo "FAIL  OceanBase 用户名编码"; exit 1; }
)
echo "ok    OceanBase 登录名与 URL 编码"

if (( failures > 0 )); then
  echo "testdb-selftest：$failures 项失败" >&2
  exit 1
fi
finished=1
echo "testdb-selftest：全部通过"
