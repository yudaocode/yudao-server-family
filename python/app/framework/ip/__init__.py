"""地区与 IP 归属地（Java yudao-spring-boot-starter-biz-ip 的 AreaUtils、IPUtils，规则同 Go 参照 `framework/ip`）。

area.csv（地区树）与 ip2region.xdb（ip2region v2 格式，只含 IPv4，区域字段是地区编号）原样取自 Java 基线 9be291b8 的
resources，第一次使用时加载（见同目录 NOTICE）。XDB 的读取按 ip2region 2.7.0 `Searcher` 自己实现（只用标准库，整份文件
读进内存，同 Java 的 `newWithBuffer`）。
"""

from __future__ import annotations

import functools
import struct
from dataclasses import dataclass, field
from pathlib import Path

from app.framework.web.body import parse_decimal_int

# 全球（Area.ID_GLOBAL）与中国（Area.ID_CHINA）
ID_GLOBAL = 0
ID_CHINA = 1
# AreaTypeEnum 的取值个数（国家、省份、城市、地区），format 用它防止死循环
_AREA_TYPE_COUNT = 4

_DIR = Path(__file__).parent
_INT_MIN, _INT_MAX = -(1 << 31), (1 << 31) - 1


@dataclass(eq=False)
class Area:
    """一个地区节点。children 按 area.csv 的行序。"""

    id: int
    name: str
    type: int | None = None
    parent: Area | None = None
    children: list[Area] = field(default_factory=list)


class IpLookupError(ValueError):
    """ip2region 抛出的异常（Java 由 GlobalExceptionHandler 按系统异常处理）。"""


@functools.cache
def _areas() -> dict[int, Area]:
    areas: dict[int, Area] = {ID_GLOBAL: Area(ID_GLOBAL, "全球")}
    links: list[tuple[int, int]] = []
    lines = (_DIR / "area.csv").read_text(encoding="utf-8").split("\n")
    for line in lines[1:]:  # 第一行是表头
        line = line.removesuffix("\r")
        if not line:
            continue
        fields = line.split(",")
        area_id, area_type, parent_id = int(fields[0]), int(fields[2]), int(fields[3])
        areas[area_id] = Area(area_id, fields[1], area_type)
        links.append((area_id, parent_id))
    # 第二遍按行序建立父子关系（Area 没有 parentId 字段）
    for area_id, parent_id in links:
        area, parent = areas[area_id], areas.get(parent_id)
        if parent is None or parent is area:
            raise ValueError(f"area.csv：{area_id} 的父节点 {parent_id} 不合法")
        area.parent = parent
        parent.children.append(area)
    return areas


def get_area(area_id: int) -> Area | None:
    """AreaUtils#getArea：不存在为 None。"""
    return _areas().get(area_id)


def format_area(area_id: int) -> str | None:
    """AreaUtils#format(id)：自下而上用空格连接名称，父节点是全球或中国时停止，最多 4 级；地区不存在时为 None。"""
    area = get_area(area_id)
    if area is None:
        return None
    names: list[str] = []
    for _ in range(_AREA_TYPE_COUNT):
        names.insert(0, area.name)
        parent = area.parent
        if parent is None or parent.id in (ID_GLOBAL, ID_CHINA):
            break
        area = parent
    return " ".join(names)


# ========== ip2region v2 XDB（ip2region 2.7.0 Searcher） ==========

_HEADER_LENGTH = 256
_VECTOR_INDEX_COLS = 256
_VECTOR_INDEX_SIZE = 8
_SEGMENT_INDEX_SIZE = 14
_SHIFT_INDEX = (24, 16, 8, 0)


@functools.cache
def _xdb() -> bytes:
    return (_DIR / "ip2region.xdb").read_bytes()


def _java_trim(text: str) -> str:
    """String#trim：去掉首尾不大于 U+0020 的字符（U+00A0、U+2003 等保留）。"""
    start, end = 0, len(text)
    while start < end and text[start] <= " ":
        start += 1
    while end > start and text[end - 1] <= " ":
        end -= 1
    return text[start:end]


def _parse_int(text: str) -> int:
    """Integer#parseInt(s)：失败时与 Java 一样是 NumberFormatException 的文案。"""
    value = parse_decimal_int(text, _INT_MIN, _INT_MAX)
    if value is None:
        raise IpLookupError(f'For input string: "{text}"')
    return value


def check_ip(ip: str) -> int:
    """Searcher#checkIP：按 `.` 拆分（String#split 丢弃末尾的空串），必须是 4 段；每段按 Integer#parseInt 解析，
    大于 255 报错，负数不拦截（按 long 左移后截取低 32 位）。"""
    parts = ip.split(".")
    if len(parts) > 1:
        while parts and parts[-1] == "":
            parts.pop()
    if len(parts) != 4:
        raise IpLookupError(f"invalid ip address `{ip}`")
    value = 0
    for index, part in enumerate(parts):
        number = _parse_int(part)
        if number > 255:
            raise IpLookupError(f"ip part `{part}` should be less then 256")
        value |= number << _SHIFT_INDEX[index]
    return value & 0xFFFFFFFF


def search(ip: int) -> str | None:
    """Searcher#search(long)：按向量索引定位段索引区间，再二分查找；找不到时为 None。"""
    data = _xdb()
    index = _HEADER_LENGTH + (ip >> 24 & 0xFF) * _VECTOR_INDEX_COLS * _VECTOR_INDEX_SIZE
    index += (ip >> 16 & 0xFF) * _VECTOR_INDEX_SIZE
    start, end = struct.unpack_from("<ii", data, index)
    low, high = 0, (end - start) // _SEGMENT_INDEX_SIZE
    while low <= high:
        middle = (low + high) >> 1
        offset = start + middle * _SEGMENT_INDEX_SIZE
        start_ip, end_ip, length, pointer = struct.unpack_from("<IIHI", data, offset)
        if ip < start_ip:
            high = middle - 1
        elif ip > end_ip:
            low = middle + 1
        else:
            return data[pointer : pointer + length].decode("utf-8")
    return None


def get_area_id(ip: str) -> int:
    """IPUtils#getAreaId(String)：Java String#trim 后经 Searcher#search(String) 查到区域字段，按 Integer#parseInt 解析。
    IP 不合法（含 IPv6）、查不到或区域不是整数时抛 IpLookupError（文案同 Java 对应异常）。"""
    region = search(check_ip(_java_trim(ip)))
    if region is None:
        raise IpLookupError("ip2region 查不到该 IP 的区域：Cannot parse null string")
    return _parse_int(region)
