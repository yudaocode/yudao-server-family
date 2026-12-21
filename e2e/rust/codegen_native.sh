#!/usr/bin/env bash
# 代码生成 Rust 原生后端的编译与 HTTP 验收。用法见 --help。
set -euo pipefail

usage() {
  cat <<'EOF'
用法：e2e/rust/codegen_native.sh [选项]

按库（默认 MySQL、PostgreSQL 各一遍）验收代码生成输出的 Rust 原生后端：
  1. run.sh（当前构建的服务）：探测表（e2e/rust/codegen_native/<库>.sql）在服务启动前建好，
     codegen_native_generate.py 经 HTTP 导入、修改生成配置、预览，并把下载的 zip 写到本轮目录
     （PostgreSQL 另核对自定义枚举与 timestamptz 的表输出 Java 后端，不下载）；
  2. 把 rust/ 复制到本轮目录（不含 target），codegen_native_apply.py 按生成的 mod.rs 里的接入步骤
     接入五张表（Infra 的订单、到访、标记、别名和 System 的状态）的代码，cargo fmt 后检查整个工作区，cargo build -p yudao-server，并对 yudao-module-infra 和 yudao-module-system
     跑 clippy -D warnings；
  3. run.sh --server-bin <副本编译的服务>：新的专用库在启动前执行探测表与生成的菜单 SQL，
     codegen_native_crud.py 经 HTTP 读写生成的接口并用 SQL 核对库内状态。
两段 run.sh 各自新建并清理数据库与 Redis 容器（见 run.sh --help）。

先构建服务：(cd rust && cargo build -p yudao-server)

选项：
  --db KIND             只跑一种库：mysql 或 postgresql（默认两种都跑）
  --server-bin PATH     第一段用的服务，默认 rust/target/debug/yudao-server
  --target-dir DIR      副本的 CARGO_TARGET_DIR，默认 <本轮目录>/target
  --work-dir DIR        父目录（不存在时创建），默认 e2e/rust/target/codegen-native；本轮目录是其中
                        用 mktemp 新建的 run.XXXXXXXX，复制、同步与清理只作用于本轮目录，父目录里的
                        其它文件不动
  --keep-work           成功时也保留本轮目录（失败时总是保留）
  -h, --help            显示本说明
其余参数（如 --docker-context）原样传给两段 run.sh。
EOF
}

E2E_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$E2E_DIR/../.." && pwd)"
DBS=(mysql postgresql)
SERVER_BIN="$REPO_ROOT/rust/target/debug/yudao-server"
TARGET_DIR=""
WORK_PARENT=""
KEEP_WORK=0
RUN_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --db)
      [[ "${2:-}" == mysql || "${2:-}" == postgresql ]] || { echo "--db 只能是 mysql 或 postgresql" >&2; exit 2; }
      DBS=("$2"); shift 2 ;;
    --server-bin) SERVER_BIN="${2:?--server-bin 需要参数}"; shift 2 ;;
    --target-dir) TARGET_DIR="${2:?--target-dir 需要参数}"; shift 2 ;;
    --work-dir) WORK_PARENT="${2:?--work-dir 需要参数}"; shift 2 ;;
    --keep-work) KEEP_WORK=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) RUN_ARGS+=("$1"); shift ;;
  esac
done

log() { printf '[codegen-native] %s\n' "$*" >&2; }

[[ -x "$SERVER_BIN" ]] || { log "找不到服务可执行文件 $SERVER_BIN"; exit 1; }
command -v cargo >/dev/null || { log "找不到 cargo"; exit 1; }
# 本轮目录的复制与清理自检（不连库、不编译，几秒）：每次验收都跑，不靠单独手工执行。
# codegen_native_workdir_check.py 把本脚本复制到只含替身的临时布局里运行，那里没有这个文件，所以不会递归。
if [[ -f "$E2E_DIR/codegen_native_workdir_check.py" ]]; then
  log "本轮目录自检"
  python3 -I "$E2E_DIR/codegen_native_workdir_check.py" >&2 || { log "本轮目录自检失败"; exit 1; }
fi
WORK_PARENT="${WORK_PARENT:-$E2E_DIR/target/codegen-native}"
mkdir -p "$WORK_PARENT"
WORK_DIR="$(mktemp -d "$(cd -- "$WORK_PARENT" && pwd)/run.XXXXXXXX")"
TARGET_DIR="${TARGET_DIR:-$WORK_DIR/target}"
SCRATCH="$WORK_DIR/workspace"
# 副本与 --server-bin 可能共用 target 目录，先复制一份，第一段始终用未接入生成代码的服务
cp "$SERVER_BIN" "$WORK_DIR/yudao-server-base"
SERVER_BIN="$WORK_DIR/yudao-server-base"
SUCCEEDED=0

finish() {
  local status=$?
  if [[ $SUCCEEDED -eq 1 && $KEEP_WORK -eq 0 ]]; then
    rm -rf "$WORK_DIR"
  else
    log "本轮目录保留在 $WORK_DIR"
  fi
  exit "$status"
}
trap finish EXIT

for db in "${DBS[@]}"; do
  out="$WORK_DIR/$db"
  mkdir -p "$out"
  log "[$db] 第一段：导入、预览与下载"
  "$E2E_DIR/run.sh" --db "$db" --server-bin "$SERVER_BIN" --init-sql-dir "$E2E_DIR/codegen_native" \
    --pattern 'codegen_native_generate.py' --output-dir "$out" "${RUN_ARGS[@]+"${RUN_ARGS[@]}"}"

  log "[$db] 接入临时副本并编译"
  mkdir -p "$SCRATCH"
  rsync -a --delete --exclude target "$REPO_ROOT/rust/" "$SCRATCH/rust/"
  python3 -I "$E2E_DIR/codegen_native_apply.py" "$out" "$SCRATCH/rust" "$db"
  mkdir -p "$out/generated"
  for module in "$SCRATCH"/rust/{infra,system}/src/demo*/; do
    [[ -d "$module" ]] || continue
    module="${module%/}"
    name="$(basename -- "$module")"
    cp -R "$module" "$out/generated/$name"
    cp "$(dirname "$module")/entity/$name.rs" "$out/generated/entity_$name.rs"
  done
  (
    cd -- "$SCRATCH/rust"
    export CARGO_TARGET_DIR="$TARGET_DIR"
    # 接入步骤 5：格式化后整个工作区应通过 fmt 检查
    cargo fmt --all
    cargo fmt --all -- --check
    cargo build -p yudao-server
    cargo clippy -p yudao-module-infra -p yudao-module-system --all-targets -- -D warnings
  )

  log "[$db] 第二段：副本服务的增删改查"
  "$E2E_DIR/run.sh" --db "$db" --server-bin "$TARGET_DIR/debug/yudao-server" --init-sql-dir "$out/init" \
    --pattern 'codegen_native_crud.py' --output-dir "$out" "${RUN_ARGS[@]+"${RUN_ARGS[@]}"}"
  log "[$db] 通过"
done
SUCCEEDED=1
log "全部通过：${DBS[*]}"
