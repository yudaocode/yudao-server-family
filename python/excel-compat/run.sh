#!/usr/bin/env bash
# 登录日志导出的 Excel 选型样板（openpyxl 3.1.5 候选，库仍待定，不进主工程依赖与默认检查）。
# 用法：bash python/excel-compat/run.sh。需要：
#   EXCEL_SAMPLES  四路共用的固定 Java 样例目录（默认 ../yudao-all-in-vben/project_duibiao/server-family/test/excel），
#                  用其中的 login-log.xlsx、login-log.headers.json、login-log.cells.json
#   JAVA_HOME      JDK 17+（编译、运行 PoiInspect）
#   M2_REPO        Maven 本地仓库（默认 ~/.m2/repository），取 POI 5.5.1 与其编译期依赖（版本照 POI 5.5.1 的 pom）
#   UV_OFFLINE=1   没有网络时只用 uv 缓存安装（uv 自身的环境变量）
# 每次运行新建 out/run-<时间>-<进程号>/：本目录 .venv 用 uv 按 requirements.txt 安装（只用于本样板）→ openpyxl 写出
# 同一行与下载头 → POI 逐格检查 Python 工作簿 → 与 Java 工作簿的 POI 结果、openpyxl 回读、下载头比较（compare.log、
# result.json）。输入的校验和记在 inputs.txt。退出码：0 全部一致，3 有不一致，其它为未完成。
set -euo pipefail
cd -- "$(dirname "$0")"
EXCEL_SAMPLES=${EXCEL_SAMPLES:-/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/excel}
JAVA_HOME=${JAVA_HOME:?需要 JDK 17+}
M2_REPO=${M2_REPO:-$HOME/.m2/repository}

[[ -x .venv/bin/python ]] || uv venv --quiet --python 3.12 .venv
uv pip install --quiet --python .venv/bin/python -r requirements.txt

mkdir -p out
OUT="$PWD/out/run-$(date +%Y%m%d-%H%M%S)-$$"
mkdir "$OUT" "$OUT/classes"
echo "本轮输出：$OUT"

JARS=(
  org/apache/poi/poi/5.5.1/poi-5.5.1.jar
  org/apache/poi/poi-ooxml/5.5.1/poi-ooxml-5.5.1.jar
  org/apache/poi/poi-ooxml-lite/5.5.1/poi-ooxml-lite-5.5.1.jar
  org/apache/xmlbeans/xmlbeans/5.3.0/xmlbeans-5.3.0.jar
  org/apache/commons/commons-compress/1.28.0/commons-compress-1.28.0.jar
  org/apache/commons/commons-lang3/3.18.0/commons-lang3-3.18.0.jar
  org/apache/commons/commons-collections4/4.5.0/commons-collections4-4.5.0.jar
  org/apache/commons/commons-math3/3.6.1/commons-math3-3.6.1.jar
  commons-io/commons-io/2.21.0/commons-io-2.21.0.jar
  commons-codec/commons-codec/1.20.0/commons-codec-1.20.0.jar
  com/zaxxer/SparseBitSet/1.3/SparseBitSet-1.3.jar
  com/github/virtuald/curvesapi/1.08/curvesapi-1.08.jar
  org/apache/logging/log4j/log4j-api/2.24.3/log4j-api-2.24.3.jar
)
CP=$(printf "$M2_REPO/%s:" "${JARS[@]}")

{
  echo "samples: $EXCEL_SAMPLES"
  (cd -- "$EXCEL_SAMPLES" && shasum -a 256 login-log.xlsx login-log.headers.json login-log.cells.json)
  echo "java: $("$JAVA_HOME/bin/java" -version 2>&1 | head -n 1)"
  echo "python: $(.venv/bin/python --version)"
  echo "openpyxl: $(.venv/bin/python -c 'import openpyxl; print(openpyxl.__version__)')"
  echo "poi classpath sha256:"
  for jar in "${JARS[@]}"; do shasum -a 256 "$M2_REPO/$jar" | sed "s|$M2_REPO/||"; done
  echo "harness: $(git rev-parse HEAD)，本目录未提交改动 $(git status --porcelain -- . | wc -l | tr -d ' ') 个文件"
} >"$OUT/inputs.txt"

"$JAVA_HOME/bin/javac" -encoding UTF-8 -nowarn -d "$OUT/classes" -cp "$CP" PoiInspect.java
.venv/bin/python -I login_log.py write "$OUT/python-login-log.xlsx" "$OUT/python-login-log.headers.json"
"$JAVA_HOME/bin/java" -cp "$OUT/classes:$CP" PoiInspect "$OUT/python-login-log.xlsx" "$OUT/python-login-log.cells.json" \
  2>"$OUT/java-stderr.log"
rc=0
.venv/bin/python -I login_log.py compare "$EXCEL_SAMPLES" "$OUT/python-login-log.xlsx" \
  "$OUT/python-login-log.headers.json" "$OUT/python-login-log.cells.json" "$OUT/result.json" | tee "$OUT/compare.log" \
  || rc=${PIPESTATUS[0]}
exit "$rc"
