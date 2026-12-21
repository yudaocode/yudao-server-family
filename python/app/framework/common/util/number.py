"""Java 的 double、float 取值规则（生成代码的 Double、Float 字段在请求体、查询条件与写库时共用）。

- double：十进制文本按 `Double.parseDouble`（正确舍入，上溢为 ±Infinity、下溢为 ±0.0，不报错），Python 的 `float()`
  同样正确舍入；
- float：按 `Float.parseFloat` 从十进制直接舍入到单精度（不经 double 两次舍入）：这里先用 double 判出上溢、下溢，
  其余按精确的有理数舍入到 24 位尾数（含次正规数，平局取偶），大于等于 2^128 - 2^103 时为 Infinity；
- 单精度的十进制文本：从两位有效数字起取能还原同一单精度值的最短写法（JDK 17 个别值不是最短，未逐一对照）。

固定 Java 9be291b8 的实跑见 `tests/framework/fixtures/decimal_notnull_java_probe.tsv`（请求体）与 python/AGENTS.md
第 13 节。
"""

from __future__ import annotations

import math
import re
from decimal import Decimal
from fractions import Fraction

# 舍入后达到 2^128 即上溢：Float.MAX_VALUE 与 2^128 的中点（2^128 - 2^103）平局取偶，进到 2^128，也是 Infinity
_FLOAT_LIMIT = Fraction(2**128)
_FLOAT_MANTISSA_BITS = 24
_FLOAT_MIN_EXPONENT = -126

# Double.valueOf / Float.valueOf（FloatingDecimal.readJavaFormatString）的写法，文本已去掉首尾空白：
# 可带正负号；NaN、Infinity；十进制（`1.`、`.5`、指数）或十六进制（`0x1.8p1`，p 指数必填），末尾可带 f/F/d/D
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[fFdD]?", re.ASCII)
_HEX = re.compile(r"([+-]?)0[xX]([0-9a-fA-F]*)(?:\.([0-9a-fA-F]*))?[pP]([+-]?[0-9]+)[fFdD]?", re.ASCII)
_SPECIAL = re.compile(r"([+-]?)(NaN|Infinity)", re.ASCII)


def round_float32(text: str) -> float:
    """十进制文本（Python `float()` 能读的写法）按 `Float.parseFloat` 舍入到单精度，返回该单精度值（double 表示）。"""
    approx = float(text)
    if approx == 0.0 or not math.isfinite(approx):
        # double 已上溢或下溢：单精度的范围更小，结果相同（符号随原值）
        return approx
    return _round_exact(Fraction(Decimal(text)))


def _round_exact(value: Fraction) -> float:
    """精确有理数舍入到最近的单精度（平局取偶），上溢为 ±Infinity，下溢为 ±0.0。"""
    sign = -1.0 if value < 0 else 1.0
    magnitude = abs(value)
    if magnitude == 0:
        return 0.0 * sign
    exponent = magnitude.numerator.bit_length() - magnitude.denominator.bit_length()
    if Fraction(2) ** exponent > magnitude:
        exponent -= 1
    exponent = max(exponent, _FLOAT_MIN_EXPONENT)
    quantum = Fraction(2) ** (exponent - _FLOAT_MANTISSA_BITS + 1)
    rounded = round(magnitude / quantum) * quantum  # Fraction 的 round 平局取偶
    if rounded >= _FLOAT_LIMIT:
        return math.inf * sign
    return float(rounded) * sign


def float32_text(value: float) -> str:
    """单精度值（double 表示）的十进制写法。Java 的科学计数法至少保留两位有效数字，最小正数写成 1.4E-45。"""
    if value == 0.0 or not math.isfinite(value):
        return repr(value)
    for digits in range(2, 10):
        text = f"{value:.{digits}g}"
        if round_float32(text) == value:
            return text
    return repr(value)


def parse_float(text: str, single: bool) -> float | None:
    """`Double.valueOf` / `Float.valueOf`（文本已去掉空白）；不是 Java 能读的写法时为 None。"""
    special = _SPECIAL.fullmatch(text)
    if special is not None:
        if special[2] == "NaN":
            return math.nan
        return -math.inf if special[1] == "-" else math.inf
    if _DECIMAL.fullmatch(text) is not None:
        number = text[:-1] if text[-1] in "fFdD" else text
        return round_float32(number) if single else float(number)
    hexa = _HEX.fullmatch(text)
    if hexa is None or not (hexa[2] or hexa[3]):
        return None
    negative = hexa[1] == "-"
    exponent_text = hexa[4]
    digits = exponent_text.lstrip("+-").lstrip("0") or "0"
    positive = not exponent_text.startswith("-")
    # FloatingDecimal#parseHexString 按 Integer.parseInt 读指数：超出 int 时（尾数非零）按指数的正负直接为 ±Infinity
    # 或 ±0.0。先看位数再转换，避免超长指数触发 Python 的整数位数上限（评审 R1-DEEPSEEK-02）
    if len(digits) > 10 or (len(digits) == 10 and digits > "2147483647"):
        if not (hexa[2] + (hexa[3] or "")).strip("0"):
            return -0.0 if negative else 0.0
        return (math.inf if positive else 0.0) * (-1.0 if negative else 1.0)
    exponent = int(digits) if positive else -int(digits)
    return _hex_value(negative, hexa[2], hexa[3] or "", exponent, single)


def _hex_value(negative: bool, whole: str, fraction: str, exponent: int, single: bool) -> float:
    """十六进制写法 `0x整数.小数p指数`：double 按 float.fromhex（正确舍入，上溢时 Java 为 Infinity），float 按精确值
    舍入到单精度。"""
    sign = -1.0 if negative else 1.0
    mantissa = int(whole + fraction or "0", 16)
    if mantissa == 0:
        return 0.0 * sign
    # 只看数量级判断上溢、下溢，避免对超大指数做精确运算
    magnitude = mantissa.bit_length() + exponent - 4 * len(fraction)
    if magnitude > 1100:
        return math.inf * sign
    if magnitude < -1200:
        return 0.0 * sign
    if single:
        return _round_exact(Fraction(mantissa) * Fraction(2) ** (exponent - 4 * len(fraction))) * sign
    try:
        return float.fromhex(f"0x{whole or '0'}.{fraction}p{exponent}") * sign
    except OverflowError:
        return math.inf * sign
