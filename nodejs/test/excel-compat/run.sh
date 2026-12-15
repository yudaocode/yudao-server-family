#!/usr/bin/env bash
# ExcelJS 候选与 Java 基线 ExcelUtils 的兼容性测试（Excel 选型证据，库仍待定，不进主工程依赖与默认测试）。
# 用法：bash test/excel-compat/run.sh（在 nodejs/ 下）。需要：
#   EXCEL_SAMPLES     固定的 Java 用户导入模板、空值样例与预期 JSON 目录（默认 ../yudao-all-in-vben/project_duibiao/server-family/test/excel）
#   JAVA_SERVER_JAR   Java 基线 9be291b8 构建的 yudao-server.jar（默认 /Users/yunai/Java/yudao-boot-mini-jdk17/yudao-server/target/yudao-server.jar）。
#                     jar 内 yudao 模块的版本须是基线 pom 的 <revision>（2026.11-SNAPSHOT），否则中止：那里的旧构建是
#                     2026.10-SNAPSHOT，需从 9be291b8 的干净归档重新构建后传入
#   JAVA_HOME         JDK 17+
# 每次运行新建 out/run-<时间>-<进程号>/：从本次的 jar 取出 Fesod、POI 与 yudao 模块（classpath 只含这些）→ 编译 JavaExcel →
# 生成边界样例 → ExcelJS 读共享样例并写模板、导出、日期样例（失败即中止）→ Java 真实 ExcelUtils.write 写同样三份与 BIFF →
# 模板按 Vue 下载名改名 .xls → Java 逐格检查、读取全部样例 → ExcelJS 逐个读取（带与不带 zip 检查，单独进程测峰值内存）→
# compare.mjs 汇总（compare.md、result.json）。输入的校验和记在 inputs.txt。
set -euo pipefail
cd -- "$(dirname "$0")"
EXCEL_SAMPLES=${EXCEL_SAMPLES:-/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/excel}
JAVA_SERVER_JAR=${JAVA_SERVER_JAR:-/Users/yunai/Java/yudao-boot-mini-jdk17/yudao-server/target/yudao-server.jar}
JAVA_HOME=${JAVA_HOME:?需要 JDK 17+}
export EXCEL_SAMPLES
# exceljs-user.mjs 直接引用 src 的 .ts（Node 24 去类型执行），不打印实验特性警告
export NODE_OPTIONS="${NODE_OPTIONS:-} --disable-warning=ExperimentalWarning"

# Java 基线 9be291b8 根 pom 的 <revision>；jar 的版本只能证明不是更早或更晚的快照，与提交的绑定靠构建记录（AGENTS 第 9 节）
EXPECTED_YUDAO_VERSION=2026.11-SNAPSHOT
YUDAO_JARS=$({ unzip -Z1 "$JAVA_SERVER_JAR" 'BOOT-INF/lib/yudao-*' || true; } | sed 's|^BOOT-INF/lib/||' | sort)
if ! grep -qx "yudao-spring-boot-starter-excel-${EXPECTED_YUDAO_VERSION}.jar" <<<"$YUDAO_JARS" \
  || grep -v -- "-${EXPECTED_YUDAO_VERSION}.jar\$" <<<"$YUDAO_JARS" | grep -q .; then
  echo "${JAVA_SERVER_JAR} 的 yudao 模块不是 ${EXPECTED_YUDAO_VERSION}（Java 基线 9be291b8），请从基线重新构建：" >&2
  echo "$YUDAO_JARS" >&2
  exit 1
fi

mkdir -p out
OUT="$PWD/out/run-$(date +%Y%m%d-%H%M%S)-$$"
mkdir "$OUT" "$OUT/java-lib" "$OUT/classes"
export EXCEL_COMPAT_OUT="$OUT"
echo "本轮输出：$OUT"

{
  echo "jar: $JAVA_SERVER_JAR"
  echo "jar sha256: $(shasum -a 256 "$JAVA_SERVER_JAR" | cut -d ' ' -f 1)"
  echo "yudao modules (${EXPECTED_YUDAO_VERSION}): $(tr '\n' ' ' <<<"$YUDAO_JARS")"
  echo "samples: $EXCEL_SAMPLES"
  (cd -- "$EXCEL_SAMPLES" && shasum -a 256 user-template.xlsx user-template.json user-optional-empty.xlsx user-optional-empty.json \
    login-log.xlsx login-log.headers.json login-log.cells.json)
  echo "java: $("$JAVA_HOME/bin/java" -version 2>&1 | head -n 1)"
  echo "node: $(node --version)"
  echo "exceljs: $(node -p "JSON.parse(require('fs').readFileSync('node_modules/exceljs/package.json', 'utf8')).version")"
  echo "harness: $(git rev-parse HEAD)，本目录未提交改动 $(git status --porcelain -- . | wc -l | tr -d ' ') 个文件"
} >"$OUT/inputs.txt"

(cd -- "$OUT" && unzip -q -j "$JAVA_SERVER_JAR" \
  'BOOT-INF/lib/fesod-*' 'BOOT-INF/lib/poi-*' 'BOOT-INF/lib/xmlbeans-*' 'BOOT-INF/lib/commons-*' 'BOOT-INF/lib/curvesapi-*' \
  'BOOT-INF/lib/SparseBitSet-*' 'BOOT-INF/lib/log4j-api-*' 'BOOT-INF/lib/slf4j-api-*' 'BOOT-INF/lib/yudao-common-*' \
  'BOOT-INF/lib/yudao-module-system-*' 'BOOT-INF/lib/yudao-spring-boot-starter-excel-*' 'BOOT-INF/lib/hutool-all-*' \
  'BOOT-INF/lib/guava-*' 'BOOT-INF/lib/failureaccess-*' 'BOOT-INF/lib/jackson-*' 'BOOT-INF/lib/spring-*' \
  'BOOT-INF/lib/tomcat-embed-core-*' 'BOOT-INF/lib/swagger-annotations-*' 'BOOT-INF/lib/transmittable-thread-local-*' \
  'BOOT-INF/lib/ehcache-*' -d java-lib)
(cd -- "$OUT/java-lib" && shasum -a 256 -- *.jar) >"$OUT/java-lib.sha256"
CP=$(ls "$OUT"/java-lib/*.jar | tr '\n' ':')
"$JAVA_HOME/bin/javac" -encoding UTF-8 -proc:none -nowarn -d "$OUT/classes" -cp "$CP" JavaExcel.java
java() { "$JAVA_HOME/bin/java" -Xmx1g -cp "$OUT/classes:$CP" JavaExcel "$@" 2>>"$OUT/java-stderr.log"; }
: >"$OUT/java-stderr.log"

node cases.mjs
rc=0
node samples.mjs || rc=$?
case $rc in
  0) ;;
  3) echo "共享样例或 ExcelJS 自身回读与预期不一致（结果已写出：$OUT/exceljs-samples.json）" >&2; exit 1 ;;
  *) echo "samples.mjs 未完成（退出码 ${rc}），中止" >&2; exit 1 ;;
esac
java write-template "$OUT/java-template.xlsx" "$OUT/java-template.headers.json"
java write-export "$OUT/java-export.xlsx" "$OUT/java-export.headers.json"
java write-dates "$OUT/java-dates.xlsx" "$OUT/java-dates.headers.json"
java write-login-log "$OUT/java-login-log.xlsx" "$OUT/java-login-log.headers.json"
# 共享样例 login-log.xlsx（固定 Java 写出）原样复制进本轮目录，与本轮 Java、ExcelJS 写出的一并逐格检查
cp "$EXCEL_SAMPLES/login-log.xlsx" "$OUT/login-log.xlsx"
java inspect "$OUT/inspect-login-log.json" "$OUT/login-log.xlsx" "$OUT/java-login-log.xlsx" "$OUT/exceljs-login-log.xlsx"
java write-xls "$OUT/cases/c20-biff.xls"
# Vue 管理端把下载的模板固定存成「用户导入模版.xls」：内容不变（仍是 OOXML），只改名
cp "$OUT/java-template.xlsx" "$OUT/cases/用户导入模版.xls"
cp "$OUT/exceljs-template.xlsx" "$OUT/cases/用户导入模版-exceljs.xls"
java inspect "$OUT/inspect-compare.json" "$OUT/java-template.xlsx" "$OUT/exceljs-template.xlsx" \
  "$OUT/java-export.xlsx" "$OUT/exceljs-export.xlsx" "$OUT/java-dates.xlsx" "$OUT/exceljs-dates.xlsx"
java read "$OUT/java-read-cases.json" "$OUT/exceljs-template.xlsx" "$OUT"/cases/*

: >"$OUT/exceljs-read-cases.jsonl"
for f in "$OUT/exceljs-template.xlsx" "$OUT"/cases/*; do
  for mode in guard noguard; do
    line=$(node --max-old-space-size=2048 read-one.mjs "$f" "$mode" 2>&1 | tail -n 1 || true)
    case "$line" in
      \{*) ;;
      *) line=$(node -e 'console.log(JSON.stringify({crash: process.argv[1]}))' "$line") ;;
    esac
    printf '{"file":"%s","mode":"%s","result":%s}\n' "$(basename "$f")" "$mode" "$line" >>"$OUT/exceljs-read-cases.jsonl"
  done
done
node compare.mjs
