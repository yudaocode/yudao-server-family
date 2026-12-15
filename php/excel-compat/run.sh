#!/usr/bin/env bash
# Excel 选型取证（不进主工程依赖与默认检查）：在临时镜像 yudao-family-php:8.4-ftp-zip-probe（probe.Dockerfile，主镜像加
# zip 扩展）里安装本目录 composer.lock 固定的 PhpSpreadsheet、OpenSpout，读取固定的 Java 用户导入样例，与样例目录里的
# 预期 JSON（javaImportRows）比较；先核对样例的 SHA-256 与 README 一致。另用两库写出登录日志导出的同一行，与 Java
# 写出的 login-log.xlsx 的 POI 逐格结果、响应头比较（write.php、cells.py）。结果写到 out/（已忽略）。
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
# 登录日志导出（README「登录日志导出」）：固定 Java 9be291b8 写出的工作簿、POI 逐格结果与响应头
expect_sha login-log.xlsx bc1e0d5280828b21d4bcd92549835aa96da48ae9e0334ee5d7799f582a01b50d
expect_sha login-log.cells.json 0159817646a3e2b3c634e1fdc7827e131fc769e97d8adb1474808bd53b7f7af2
expect_sha login-log.headers.json f0535c2f5a12de1337b2936c22588b883732729f9b1214c9ecd9446d77fbee76
fixture_sha() {
  local actual
  actual="$(shasum -a 256 "$HERE/fixtures/$1" | cut -d' ' -f1)"
  [[ "$actual" == "$2" ]] || { echo "夹具 $1 的 SHA-256 是 $actual，应为 $2" >&2; exit 1; }
}
fixture_sha decimal16-numeric.xlsx 6aa5ca8c716de078b52824ef68c8c0eaef40e67611e1c714af772ad291c0975c
fixture_sha decimal16-text.xlsx e4df461d314b35c7fc52b8dd1a77f6b4aa84a335ae2ebcc38515b2d6ae1ee0c3
fixture_sha decimal17-numeric.xlsx 222fb4c847f6726e77e40fe2c70c0d28834ad8b0167d0876be1ef1fbe27708d0
fixture_sha decimal17-text.xlsx 538ae164bd32c12ec709491d2722f2427d03f39669585f733fc74e238e2cc141
# f2e00d9 复核的工作簿（独立验收 test/php/f2e00d9-Excel候选数值文本与公式独立验收.md）：文本、数值、科学计数法、末尾 .0、
# 超出 long、布尔、有数值缓存与没有缓存的公式；f2e00d9/java.json 是固定 Java 9be291b8 ExcelUtils.read 的读回
F2E00D9=(c21-dept-long-text c22-dept-long-overflow c23-dept-long-numeric c24-dept-numeric-literal c27-dept-numeric-18-digits
  c28-dept-numeric-16-17-digits nocache-dept row-02 row-03 row-04 row-05 row-06 row-07 row-08 row-09 row-10 row-11)
fixture_sha f2e00d9/java.json 056a5f524cc972b96406e788bc3ebe53edb0569f79f5c9ed71cd71f3eed7570f
fixture_sha f2e00d9/c21-dept-long-text.xlsx 2ceb09e8d233e4269c349c6d11be403a2617f5f4fc4a79a63863277016b2149d
fixture_sha f2e00d9/c22-dept-long-overflow.xlsx fa8965d40b18c5db3b58b63710fa9d3ebd16e92e5482187e5e422c8ed02dad39
fixture_sha f2e00d9/c23-dept-long-numeric.xlsx 17650185ee012a0e1f09ed20f100bb528fb4c5fe936e8513fa2ef965e60ea15d
fixture_sha f2e00d9/c24-dept-numeric-literal.xlsx 1602b039202f4038acc5e61854bd530af2d12d5a2692d6d59ce668e09ad907be
fixture_sha f2e00d9/c27-dept-numeric-18-digits.xlsx 5fa8a9bd1e254ab33e0e515ee3fa203f211f1806e986e309281f20f8fdd23637
fixture_sha f2e00d9/c28-dept-numeric-16-17-digits.xlsx 6549af5e3925b4c757e778f1adacc29868e7b29ede3a0a7f435b281ee1b9ce12
fixture_sha f2e00d9/nocache-dept.xlsx b11a8d56e609c566adbfbb6fd0282323dfe735330aeffa1609272526727dfc3a
fixture_sha f2e00d9/row-02.xlsx 38123ab0fdfbfdab2ad534637e572d8b50fe93c2e8c0486de1299f5d1f604394
fixture_sha f2e00d9/row-03.xlsx ded57c30be0da17a5dec65f8c3d2e92a5f9e3ccc8165c0b1b67a8653db3fc607
fixture_sha f2e00d9/row-04.xlsx d4a4da7028e7a2eeb736e29c920e5cf406a358a3f13b06b21356e548c6f5de59
fixture_sha f2e00d9/row-05.xlsx d6ca6ca8e4bd4274c3c0320a6b899d1c54c7699e42287b6cac30388bfeb7ab16
fixture_sha f2e00d9/row-06.xlsx 2793e9642fb45b647f39c83fc3a97eb95efc11bb1e5271e2abb02f3affa0b472
fixture_sha f2e00d9/row-07.xlsx 82bf21b94a74cb19baaed64587b63c353dfc2c7bad6a45875de7f4ba596489f4
fixture_sha f2e00d9/row-08.xlsx 61e1db2fa7f92f54ba9b72c3766b5df84abc7a8e4767301b8db92afa21dcc40f
fixture_sha f2e00d9/row-09.xlsx 84306e09d6f27518d1f9c2cf49f779d79f8e867e5653a329ef2cc888b6a07b33
fixture_sha f2e00d9/row-10.xlsx a79ef34b1bbfb0587965bf6cde2138a386f1f2e615b6ae1ccbf311f30d240044
fixture_sha f2e00d9/row-11.xlsx c93549b7ea4403256116aa6bcde398ec785b9aedde6153130eb437e185f541cf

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
  # f2e00d9 的工作簿：全部字段与行序按 f2e00d9/java.json 比较（部门编号按十进制文本）
  for sample in "${F2E00D9[@]}"; do
    if ! run php read.php "$library" "/work/fixtures/f2e00d9/$sample.xlsx" >"$HERE/out/$library-$sample.json" 2>"$HERE/out/$library-$sample.err"; then
      echo "$library $sample.xlsx: 读取失败（$(tail -n 1 "$HERE/out/$library-$sample.err")）" >&2
      status=1
      continue
    fi
    if python3 -I - "$HERE/out/$library-$sample.json" "$HERE/fixtures/f2e00d9/java.json" "$sample.xlsx" <<'PY'
import json
import sys

got = json.load(open(sys.argv[1], encoding="utf-8"))
want = json.load(open(sys.argv[2], encoding="utf-8"))[sys.argv[3]]
rows = [dict(row, deptId=None if row["deptId"] is None else str(row["deptId"])) for row in got["rows"]]
same = json.dumps(rows, ensure_ascii=False) == json.dumps(want, ensure_ascii=False)
print(f"{got['library']} {got['version']} {sys.argv[3]} {len(rows)} 行: {'一致' if same else '不一致'}")
if not same:
    for index, (a, b) in enumerate(zip(rows, want)):
        if a != b:
            print(f"  第 {index + 1} 行 PHP {a.get('deptId')} Java {b.get('deptId')}")
sys.exit(0 if same else 1)
PY
    then :; else status=1; fi
  done
done

# 登录日志导出的写出层：write.php 用各库写出与 Java 样例同一行，cells.py（标准库读 XML，不经被比较的库）转成 POI
# 逐格结果的结构后逐字段比较；先确认 cells.py 对 Java 写出的 login-log.xlsx 得到与 login-log.cells.json 完全相同的结果
python3 -I "$HERE/cells.py" dump "$EXCEL_SAMPLES/login-log.xlsx" >"$HERE/out/java-login-log.cells.json"
if python3 -I - "$HERE/out/java-login-log.cells.json" "$EXCEL_SAMPLES/login-log.cells.json" <<'PY'
import json
import sys

same = json.load(open(sys.argv[1], encoding="utf-8")) == json.load(open(sys.argv[2], encoding="utf-8"))
print(f"cells.py 读 Java login-log.xlsx 与 POI 逐格结果: {'一致' if same else '不一致'}")
sys.exit(0 if same else 1)
PY
then :; else status=1; fi
# OpenSpout 拼接浮点按 ini precision：正式比较用 precision=-1；缺省 14 位另跑一次，只允许登录时间的值不同
for variant in phpspreadsheet openspout openspout-precision14; do
  library="${variant%%-*}"
  php_args=(php)
  [[ "$variant" == openspout ]] && php_args=(php -d precision=-1)
  name="$variant-login-log"
  if ! run "${php_args[@]}" write.php "$library" "/work/out/$name.xlsx" "/work/out/$name.headers.json" 2>"$HERE/out/$name.err"; then
    echo "$variant login-log: 写出失败（$(tail -n 1 "$HERE/out/$name.err")）" >&2
    status=1
    continue
  fi
  python3 -I "$HERE/cells.py" dump "$HERE/out/$name.xlsx" >"$HERE/out/$name.cells.json"
  compare_output="$(python3 -I "$HERE/cells.py" compare "$HERE/out/$name.cells.json" "$EXCEL_SAMPLES/login-log.cells.json" login-log.xlsx)" && same=1 || same=0
  [[ -n "$compare_output" ]] && echo "$compare_output"
  differences="$(grep -c '差异：' <<<"$compare_output" || true)"
  if [[ "$variant" == openspout-precision14 ]]; then
    if [[ "$differences" == 1 ]] && grep -q 'rows\[1\]\.cells\[6\]\.value' <<<"$compare_output"; then
      echo "$variant login-log.xlsx: 只有登录时间的序列数不同（14 位）"
    else
      echo "$variant login-log.xlsx: 差异超出登录时间的序列数" >&2
      status=1
    fi
    continue
  fi
  if python3 -I - "$HERE/out/$name.headers.json" "$EXCEL_SAMPLES/login-log.headers.json" <<'PY'
import json
import sys

# 键序与值都比较
got = list(json.load(open(sys.argv[1], encoding="utf-8")).items())
want = list(json.load(open(sys.argv[2], encoding="utf-8")).items())
print(f"  响应头: {'一致' if got == want else f'不一致 PHP {got} Java {want}'}")
sys.exit(0 if got == want else 1)
PY
  then :; else status=1; fi
  if [[ "$same" == 1 ]]; then
    echo "$variant login-log.xlsx: 逐格一致"
  else
    echo "$variant login-log.xlsx: 逐格不一致" >&2
    status=1
  fi
done
exit "$status"
