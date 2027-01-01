#!/usr/bin/env bash
# 六端使用相同的接口断言。服务构建、数据隔离和清理由原入口负责。
set -eu
dir="$(cd -- "$(dirname -- "$0")" && pwd)"
usage() {
    echo "用法：e2e/run.sh <rust|go|nodejs|python|dotnet|php> [--only 模块或完整ID,...] [--db 数据库] [各端启动选项]"
    echo "      六端共有数据库 mysql、mariadb、tidb、oceanbase、postgresql、kingbase、highgo、opengauss。"
    echo "      Rust、Go、Node、Python、PHP 另可选 polardb、mogdb、gaussdb、vastbase；Go、Node、.NET 另可选 sqlserver；Python 另可选 oracle。"
    echo "      能选不代表已通过验收，结果见 e2e/进度.md。"
    echo "      e2e/run.sh <lang> --native 模块名 [启动选项]  仅运行指定部署检查"
    echo "      e2e/run.sh --list  列出六端共用的 HTTP 用例"
}
case "${1:-}" in
  --list) exec python3 -I -B "$dir/run_tests.py" --list ;;
  --help|-h) usage; exit 0 ;;
  rust|go|nodejs|python|dotnet|php) lang=$1; shift ;;
  *) usage >&2; exit 2 ;;
esac
# --only 后传逗号分隔的公共模块、类或方法 ID，便于在另一种配置下补跑。
export E2E_ONLY="" E2E_NATIVE=""
if [[ "${1:-}" == --native ]]; then
  export E2E_NATIVE="${2:?请给出本语言部署检查模块}"
  shift 2
fi
if [[ "${1:-}" == --only ]]; then
  export E2E_ONLY="${2:?请给出公共模块、类或方法 ID}"
  shift 2
fi
exec bash "$dir/$lang/run.sh" "$@"
