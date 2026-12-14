#!/usr/bin/env bash
# ExcelJS 候选与 Java 基线 ExcelUtils 的兼容性测试（Excel 选型证据，库仍待定，不进主工程依赖与默认测试）。
# 用法：bash test/excel-compat/run.sh（在 nodejs/ 下）。需要：
#   EXCEL_SAMPLES     固定的 Java 用户导入模板、空值样例与预期 JSON 目录（默认 ../yudao-all-in-vben/project_duibiao/server-family/test/excel）
#   JAVA_SERVER_JAR   Java 基线 9be291b8 构建的 yudao-server.jar（默认 /Users/yunai/Java/yudao-boot-mini-jdk17/yudao-server/target/yudao-server.jar）
#   JAVA_HOME         JDK 17+
# 步骤：从 fat jar 取出 Fesod、POI 与 yudao 模块 → 编译 JavaExcel → 生成边界样例 → ExcelJS 读共享样例并写模板/导出 →
# Java 逐格检查两边的模板/导出、读取全部样例 → ExcelJS 逐个读取（带与不带 zip 检查，单独进程测峰值内存）→ compare.mjs 汇总。
set -euo pipefail
cd -- "$(dirname "$0")"
EXCEL_SAMPLES=${EXCEL_SAMPLES:-/Users/yunai/Java/yudao-all-in-vben/project_duibiao/server-family/test/excel}
JAVA_SERVER_JAR=${JAVA_SERVER_JAR:-/Users/yunai/Java/yudao-boot-mini-jdk17/yudao-server/target/yudao-server.jar}
JAVA_HOME=${JAVA_HOME:?需要 JDK 17+}
export EXCEL_SAMPLES

mkdir -p out/java-lib out/classes
(cd out && rm -rf cases && unzip -q -o -j "$JAVA_SERVER_JAR" \
  'BOOT-INF/lib/fesod-*' 'BOOT-INF/lib/poi-*' 'BOOT-INF/lib/xmlbeans-*' 'BOOT-INF/lib/commons-*' 'BOOT-INF/lib/curvesapi-*' \
  'BOOT-INF/lib/SparseBitSet-*' 'BOOT-INF/lib/log4j-api-*' 'BOOT-INF/lib/slf4j-api-*' 'BOOT-INF/lib/yudao-common-*' \
  'BOOT-INF/lib/yudao-module-system-*' 'BOOT-INF/lib/yudao-spring-boot-starter-excel-*' 'BOOT-INF/lib/hutool-all-*' \
  'BOOT-INF/lib/guava-*' 'BOOT-INF/lib/failureaccess-*' 'BOOT-INF/lib/jackson-*' 'BOOT-INF/lib/spring-*' \
  'BOOT-INF/lib/tomcat-embed-core-*' 'BOOT-INF/lib/swagger-annotations-*' 'BOOT-INF/lib/transmittable-thread-local-*' \
  'BOOT-INF/lib/ehcache-*' -d java-lib)
CP=$(ls out/java-lib/*.jar | tr '\n' ':')
"$JAVA_HOME/bin/javac" -encoding UTF-8 -proc:none -nowarn -d out/classes -cp "$CP" JavaExcel.java
java() { "$JAVA_HOME/bin/java" -Xmx1g -cp "out/classes:$CP" JavaExcel "$@" 2>>out/java-stderr.log; }
: >out/java-stderr.log

node cases.mjs
node samples.mjs || true
java write-template out/java-template.xlsx
java write-export out/java-export.xlsx
java write-xls out/cases/c20-biff.xls
java inspect out/inspect-compare.json out/java-template.xlsx out/exceljs-template.xlsx out/java-export.xlsx out/exceljs-export.xlsx
java read out/java-read-cases.json out/exceljs-template.xlsx out/cases/*

: >out/exceljs-read-cases.jsonl
for f in out/exceljs-template.xlsx out/cases/*; do
  for mode in guard noguard; do
    line=$(node --max-old-space-size=2048 read-one.mjs "$f" "$mode" 2>&1 | tail -n 1 || true)
    case "$line" in
      \{*) ;;
      *) line=$(node -e 'console.log(JSON.stringify({crash: process.argv[1]}))' "$line") ;;
    esac
    printf '{"file":"%s","mode":"%s","result":%s}\n' "$(basename "$f")" "$mode" "$line" >>out/exceljs-read-cases.jsonl
  done
done
node compare.mjs
