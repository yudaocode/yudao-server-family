#!/usr/bin/env bash
# Excel 选型取证（不进主工程依赖与默认检查）：在临时镜像 yudao-family-php:8.4-ftp-zip-probe（probe.Dockerfile，主镜像加
# zip 扩展）里安装本目录 composer.lock 固定的 PhpSpreadsheet、OpenSpout，读取固定的 Java 用户导入样例，与样例目录里的
# 预期 JSON（javaImportRows）比较；先核对样例的 SHA-256 与 README 一致。结果写到 out/（已忽略）。
# 用法：bash php/excel-compat/run.sh；EXCEL_SAMPLES 可改样例目录。有差异时退出码 1。
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
EXCEL_SAMPLES="${EXCEL_SAMPLES:-/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/excel}"
IMAGE=yudao-family-php:8.4-ftp-zip-probe
CONTEXT="${YUDAO_DOCKER_CONTEXT:-desktop-linux}"
docker_cmd() { env -u DOCKER_HOST -u DOCKER_CONTEXT docker --context "$CONTEXT" "$@"; }

expect_sha() {
  local actual
  actual="$(shasum -a 256 "$EXCEL_SAMPLES/$1" | cut -d' ' -f1)"
  [[ "$actual" == "$2" ]] || { echo "样例 $1 的 SHA-256 是 $actual，README 为 $2" >&2; exit 1; }
}
expect_sha user-template.xlsx ceab6b291ae77d96a0baad1545f0332ba939d0606b69f69cb088936edf29f568
expect_sha user-optional-empty.xlsx 8bce35436e21a03b8e8ae71bbeb6b43f2b86cacaf1f531dc5e75b16ab602ef79

docker_cmd image inspect "$IMAGE" >/dev/null 2>&1 || docker_cmd build -q -f "$HERE/probe.Dockerfile" -t "$IMAGE" "$HERE" >/dev/null
mkdir -p "$HERE/out"
run() {
  docker_cmd run --rm -i --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$HERE:/work" -v "$EXCEL_SAMPLES:/samples:ro" -w /work "$IMAGE" "$@"
}
run composer install --no-interaction --no-progress --quiet
status=0
for library in phpspreadsheet openspout; do
  for sample in user-template user-optional-empty; do
    if ! run php read.php "$library" "/samples/$sample.xlsx" >"$HERE/out/$library-$sample.json"; then
      echo "$library $sample.xlsx: 读取失败" >&2
      status=1
      continue
    fi
    if python3 -I - "$HERE/out/$library-$sample.json" "$EXCEL_SAMPLES/$sample.json" <<'PY'
import json
import sys

got = json.load(open(sys.argv[1], encoding="utf-8"))
want = json.load(open(sys.argv[2], encoding="utf-8"))["javaImportRows"]
# 比较字段、行序与类型（int 与 str 不混同）
same = json.dumps(got["rows"], ensure_ascii=False) == json.dumps(want, ensure_ascii=False)
print(f"{got['library']} {got['version']} {sys.argv[1].rsplit('/', 1)[-1]}: {'一致' if same else '不一致'}")
sys.exit(0 if same else 1)
PY
    then :; else status=1; fi
  done
done
exit "$status"
