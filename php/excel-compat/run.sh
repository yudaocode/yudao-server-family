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
fixture_sha() {
  local actual
  actual="$(shasum -a 256 "$HERE/fixtures/$1" | cut -d' ' -f1)"
  [[ "$actual" == "$2" ]] || { echo "夹具 $1 的 SHA-256 是 $actual，应为 $2" >&2; exit 1; }
}
fixture_sha decimal16-numeric.xlsx 6aa5ca8c716de078b52824ef68c8c0eaef40e67611e1c714af772ad291c0975c
fixture_sha decimal16-text.xlsx e4df461d314b35c7fc52b8dd1a77f6b4aa84a335ae2ebcc38515b2d6ae1ee0c3
fixture_sha decimal17-numeric.xlsx 222fb4c847f6726e77e40fe2c70c0d28834ad8b0167d0876be1ef1fbe27708d0
fixture_sha decimal17-text.xlsx 538ae164bd32c12ec709491d2722f2427d03f39669585f733fc74e238e2cc141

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
  # 部门编号的数值、文本单元格（fixtures/：c5f5716 复核的 16、17 位工作簿，文本版只把 C2 改为同值的内联字符串；
  # decimal-java.json 是固定 Java 9be291b8 ExcelUtils.read 的实跑结果，Long 按 yudao Jackson 写成字符串，比较时
  # 部门编号按十进制文本比，其它字段按类型比）
  for sample in decimal16-numeric decimal16-text decimal17-numeric decimal17-text; do
    if ! run php read.php "$library" "/work/fixtures/$sample.xlsx" >"$HERE/out/$library-$sample.json"; then
      echo "$library $sample.xlsx: 读取失败" >&2
      status=1
      continue
    fi
    if python3 -I - "$HERE/out/$library-$sample.json" "$HERE/fixtures/decimal-java.json" "$sample.xlsx" <<'PY'
import json
import sys

got = json.load(open(sys.argv[1], encoding="utf-8"))
want = json.load(open(sys.argv[2], encoding="utf-8"))[sys.argv[3]]
rows = [dict(row, deptId=None if row["deptId"] is None else str(row["deptId"])) for row in got["rows"]]
same = json.dumps(rows, ensure_ascii=False) == json.dumps(want, ensure_ascii=False)
print(f"{got['library']} {got['version']} {sys.argv[3]} 部门编号 {[r['deptId'] for r in rows]}: {'一致' if same else '不一致'}")
sys.exit(0 if same else 1)
PY
    then :; else status=1; fi
  done
done
exit "$status"
