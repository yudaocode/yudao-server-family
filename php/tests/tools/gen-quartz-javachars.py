"""由 Go 版 go/internal/framework/job/javachars_gen.go（JDK 17.0.17 的 String#toUpperCase(Locale.US) 与
Character#digit 实跑结果）生成 php/app/framework/job/quartz/JavaChars.php。

用法（在仓库根执行）：python3 -I php/tests/tools/gen-quartz-javachars.py
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "go/internal/framework/job/javachars_gen.go"
TARGET = ROOT / "php/app/framework/job/quartz/JavaChars.php"


def utf16_units(code_points):
    units = []
    for cp in code_points:
        if cp > 0xFFFF:
            cp -= 0x10000
            units += [0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF)]
        else:
            units.append(cp)
    return units


def main():
    text = SOURCE.read_text(encoding="utf-8")
    upper_block = text.split("var javaUpperSpecial = map[rune]string{", 1)[1].split("\n}", 1)[0]
    digit_block = text.split("var javaDigits = map[uint16]int32{", 1)[1].split("\n}", 1)[0]
    upper = []
    for line in upper_block.strip().splitlines():
        m = re.fullmatch(r"\s*0x([0-9a-f]+):\s*\"((?:\\U[0-9a-f]{8})+)\",", line)
        if not m:
            sys.exit(f"无法识别的行：{line!r}")
        cps = [int(h, 16) for h in re.findall(r"\\U([0-9a-f]{8})", m.group(2))]
        upper.append((int(m.group(1), 16), utf16_units(cps)))
    digits = []
    for line in digit_block.strip().splitlines():
        m = re.fullmatch(r"\s*0x([0-9a-f]+):\s*(\d),", line)
        if not m:
            sys.exit(f"无法识别的行：{line!r}")
        digits.append((int(m.group(1), 16), int(m.group(2))))

    out = [
        "<?php",
        "",
        "declare(strict_types=1);",
        "",
        "namespace app\\framework\\job\\quartz;",
        "",
        "/**",
        " * JDK 17.0.17 的 String#toUpperCase(Locale.US) 与 Character#digit(char, 10) 的实跑结果（数据，不含 JDK 源码）。",
        " *",
        " * 由 tests/tools/gen-quartz-javachars.py 从 Go 版 go/internal/framework/job/javachars_gen.go 生成，不要手改。",
        " * 重建（在仓库根执行）：python3 -I php/tests/tools/gen-quartz-javachars.py",
        " */",
        "final class JavaChars",
        "{",
        "    /** 大写结果与原码点不同的码点 => 结果的 UTF-16 码元（Locale.US 没有条件映射）。 */",
        "    public const UPPER = [",
    ]
    for cp, units in upper:
        out.append(f"        0x{cp:X} => [{', '.join(f'0x{u:X}' for u in units)}],")
    out += ["    ];", "", "    /** Character#digit(char, 10) 不为 -1 的 UTF-16 码元 => 数值。 */", "    public const DIGITS = ["]
    for unit, value in digits:
        out.append(f"        0x{unit:X} => {value},")
    out += ["    ];", "}", ""]
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text("\n".join(out), encoding="utf-8")
    print(f"{TARGET}: {len(upper)} 个大写映射，{len(digits)} 个数字")


if __name__ == "__main__":
    main()
