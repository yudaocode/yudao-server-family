"""生成 app/system/mail/jsoup/EntityTable.php：HTML5 带分号的命名实体表。

来源与 Go 版 go/internal/system/mail/jsoup.go 的 jpEntityCodepoints 相同：Go 标准库 html 包的实体表
（$(go env GOROOT)/src/html/entity.go 的 entity 中以 ';' 结尾的名字与 entity2），另补 Go 表里注释掉的 nGt、nLt
两个双码点实体（与 Jsoup 1.24.1 的 2125 个名字一一对应）。

用法：python3 -I gen-jsoup-entities.py "$(go env GOROOT)/src/html/entity.go" > ../../app/system/mail/jsoup/EntityTable.php
"""

import re
import sys

SINGLE = re.compile(r"^\s*\"([A-Za-z0-9]+);\":\s*'\\[Uu]([0-9A-Fa-f]+)',\s*$")
DOUBLE = re.compile(r"^\s*\"([A-Za-z0-9]+);\":\s*\{'\\[Uu]([0-9A-Fa-f]+)',\s*'\\[Uu]([0-9A-Fa-f]+)'\},\s*$")


def php(cps):
    return '"' + "".join("\\u{%X}" % cp for cp in cps) + '"'


def main(path):
    table = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = SINGLE.match(line)
            if m:
                table[m.group(1)] = [int(m.group(2), 16)]
                continue
            m = DOUBLE.match(line)
            if m:
                table[m.group(1)] = [int(m.group(2), 16), int(m.group(3), 16)]
    table["nGt"] = [0x226B, 0x20D2]
    table["nLt"] = [0x226A, 0x20D2]
    out = sys.stdout
    out.write("<?php\n\ndeclare(strict_types=1);\n\nnamespace app\\system\\mail\\jsoup;\n\n")
    out.write("/**\n * HTML5 带分号的命名实体表（名字不含 &、;），由 tests/tools/gen-jsoup-entities.py 从 Go 标准库 html 包生成，不手改。\n"
              " * 重建（在 php/tests/tools 下执行）：\n"
              " * python3 -I gen-jsoup-entities.py \"$(go env GOROOT)/src/html/entity.go\" > ../../app/system/mail/jsoup/EntityTable.php\n */\n")
    out.write("final class EntityTable\n{\n    public const MAP = [\n")
    for name in sorted(table):
        out.write("        '%s' => %s,\n" % (name, php(table[name])))
    out.write("    ];\n}\n")


if __name__ == "__main__":
    main(sys.argv[1])
