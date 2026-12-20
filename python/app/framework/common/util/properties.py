"""JDK 17 `java.util.Properties` 的 `load(Reader)` 与遍历顺序（移植 Go 参照 `internal/framework/javaprops`）。

Spring Data Redis 把 INFO 的文本按 `Properties#load` 解析（`Converters#toProperties`），Jackson 序列化 Properties
与 `RedisConvert` 的 forEach 都按底层 `ConcurrentHashMap(8)` 的遍历顺序。本模块移植 `Properties.LineReader`、
`loadConvert` 与 `load0`，再按单线程 put 模拟 ConcurrentHashMap 的建表、扩容（transfer 的 lastRun 拆分）、树化
（treeifyBin、tryPresize）与 TreeBin 的插入，得到同样的遍历顺序。对照由 `tests/framework/fixtures/javaprops`
下 JDK 17.0.17 实跑的探针结果保证（与 Go 参照共用）。

文本按 UTF-16 码元处理（与 Java char 一致），输出时不成对的代理码元替换为 U+FFFD。
"""

from __future__ import annotations

import sys
from array import array
from dataclasses import dataclass, field

type Units = tuple[int, ...]

# ConcurrentHashMap 的常量（JDK 17）
_TREEIFY_THRESHOLD = 8
_UNTREEIFY_THRESHOLD = 6
_MIN_TREEIFY_CAPACITY = 64
_MAXIMUM_CAPACITY = 1 << 30
_HASH_BITS = 0x7FFFFFFF
# ConcurrentHashMap(8)：sizeCtl = tableSizeFor((long) (1.0 + 8 / 0.75f)) = tableSizeFor(11)
_INITIAL_SIZE_CTL = 16

_WHITESPACE = (ord(" "), ord("\t"), ord("\f"))
_CR, _LF, _BACKSLASH = ord("\r"), ord("\n"), ord("\\")
_SEPARATORS = (ord("="), ord(":"))
_COMMENTS = (ord("#"), ord("!"))
_ESCAPES = {ord("t"): ord("\t"), ord("r"): ord("\r"), ord("n"): ord("\n"), ord("f"): ord("\f")}


class MalformedUnicodeError(ValueError):
    """`\\uXXXX` 不完整或含非十六进制字符（`IllegalArgumentException("Malformed \\\\uxxxx encoding.")`）。"""

    def __init__(self) -> None:
        super().__init__("Malformed \\uxxxx encoding.")


def load(text: str) -> list[tuple[str, str]]:
    """按 `Properties#load` 解析 text，返回按 Properties 遍历顺序排列的键值（同一个键后写的值覆盖、位置不变）。"""
    reader = _LineReader(_encode(text))
    table = _Table()
    while (line := reader.read_line()) is not None:
        key, value = _split_line(line)
        table.put(key, value)
    return table.entries()


def _encode(text: str) -> list[int]:
    units = array("H")
    units.frombytes(text.encode("utf-16-le", "surrogatepass"))
    if sys.byteorder == "big":
        units.byteswap()
    return units.tolist()


def _decode(units: Units) -> str:
    data = array("H", units)
    if sys.byteorder == "big":
        data.byteswap()
    return data.tobytes().decode("utf-16-le", "replace")


class _LineReader:
    """`Properties.LineReader`：读出一个逻辑行（跳过注释与空行、合并续行、去掉行首空白）。"""

    def __init__(self, units: list[int]) -> None:
        self._in = units
        self._off = 0

    def read_line(self) -> list[int] | None:
        """返回 None 对应 Java 返回 -1。"""
        data, buf = self._in, list[int]()
        skip_white_space, appended_line_begin, preceding_backslash = True, False, False
        while True:
            if self._off >= len(data):
                if not buf:
                    return None
                if preceding_backslash:
                    buf.pop()
                return buf
            c = data[self._off]
            self._off += 1
            if skip_white_space:
                if c in _WHITESPACE:
                    continue
                if not appended_line_begin and c in (_CR, _LF):
                    continue
                skip_white_space, appended_line_begin = False, False
            if not buf and c in _COMMENTS:
                # 注释读到行尾；文件在注释里结束时返回 -1
                while True:
                    if self._off >= len(data):
                        return None
                    c = data[self._off]
                    self._off += 1
                    if c in (_CR, _LF):
                        break
                skip_white_space = True
                continue
            if c not in (_CR, _LF):
                buf.append(c)
                preceding_backslash = c == _BACKSLASH and not preceding_backslash
                continue
            if not buf:
                skip_white_space = True
                continue
            if self._off >= len(data):
                if preceding_backslash:
                    buf.pop()
                return buf
            if not preceding_backslash:
                return buf
            # 续行：去掉行尾的反斜杠，跳过下一行的行首空白；\r\n 当作一个换行
            buf.pop()
            skip_white_space, appended_line_begin, preceding_backslash = True, True, False
            if c == _CR and data[self._off] == _LF:
                self._off += 1


def _split_line(line: list[int]) -> tuple[Units, Units]:
    """`Properties#load0`：键在第一个未转义的 `=`、`:` 或空白处结束；值跳过分隔符两侧的空白（最多再吃一个
    `=` 或 `:`）。"""
    limit = len(line)
    key_len, value_start = 0, limit
    has_sep, preceding_backslash = False, False
    while key_len < limit:
        c = line[key_len]
        if c in _SEPARATORS and not preceding_backslash:
            value_start, has_sep = key_len + 1, True
            break
        if c in _WHITESPACE and not preceding_backslash:
            value_start = key_len + 1
            break
        preceding_backslash = c == _BACKSLASH and not preceding_backslash
        key_len += 1
    while value_start < limit:
        c = line[value_start]
        if c not in _WHITESPACE:
            if not has_sep and c in _SEPARATORS:
                has_sep = True
            else:
                break
        value_start += 1
    return _load_convert(line, 0, key_len), _load_convert(line, value_start, limit)


def _load_convert(data: list[int], off: int, end: int) -> Units:
    """`Properties#loadConvert`：处理 `\\uXXXX`、`\\t`、`\\r`、`\\n`、`\\f`，其它 `\\x` 得到 x。"""
    out: list[int] = []
    while off < end:
        c = data[off]
        off += 1
        if c != _BACKSLASH:
            out.append(c)
            continue
        # 反斜杠不会是区间的最后一个字符（read_line 去掉了行尾的单个反斜杠，键在未转义的分隔符处结束）
        c = data[off]
        off += 1
        if c == ord("u"):
            if off > end - 4:
                raise MalformedUnicodeError
            value = 0
            for _ in range(4):
                c = data[off]
                off += 1
                if ord("0") <= c <= ord("9"):
                    value = (value << 4) + c - ord("0")
                elif ord("a") <= c <= ord("f"):
                    value = (value << 4) + 10 + c - ord("a")
                elif ord("A") <= c <= ord("F"):
                    value = (value << 4) + 10 + c - ord("A")
                else:
                    raise MalformedUnicodeError
            out.append(value)
            continue
        out.append(_ESCAPES.get(c, c))
    return tuple(out)


def _hash_code(units: Units) -> int:
    """`String#hashCode`，按 32 位无符号表示。"""
    h = 0
    for c in units:
        h = (31 * h + c) & 0xFFFFFFFF
    return h


def _spread(h: int) -> int:
    """`ConcurrentHashMap#spread`。"""
    return (h ^ (h >> 16)) & _HASH_BITS


def _table_size_for(c: int) -> int:
    n = 1
    while n < c:
        n <<= 1
    return min(n, _MAXIMUM_CAPACITY)


@dataclass
class _Node:
    hash: int
    key: Units
    value: Units


@dataclass
class _Bin:
    """一个桶：链表或 TreeBin，nodes 是遍历顺序（链表的 next、TreeBin 的 first 链）。"""

    nodes: list[_Node]
    tree: bool = False


@dataclass
class _Table:
    """单线程使用的 ConcurrentHashMap：只模拟 put 与遍历顺序。"""

    bins: list[_Bin | None] = field(default_factory=list)
    count: int = 0
    size_ctl: int = _INITIAL_SIZE_CTL

    def put(self, key: Units, value: Units) -> None:
        """`ConcurrentHashMap#putVal`（onlyIfAbsent=false）。"""
        h = _spread(_hash_code(key))
        if not self.bins:
            self._init_table()
        i = (len(self.bins) - 1) & h
        b = self.bins[i]
        bin_count = 0
        if b is None:
            self.bins[i] = _Bin([_Node(h, key, value)])
        elif not b.tree:
            # binCount 是遍历到的节点个数：命中第 j 个为 j+1，追加到长度 L 的链表末尾为 L
            bin_count = len(b.nodes)
            replaced = False
            for j, n in enumerate(b.nodes):
                if n.hash == h and n.key == key:
                    n.value, bin_count, replaced = value, j + 1, True
                    break
            if not replaced:
                b.nodes.append(_Node(h, key, value))
            if bin_count >= _TREEIFY_THRESHOLD:
                self._treeify_bin(i)
            if replaced:
                return
        else:
            # TreeBin#putTreeVal：已有的键原地替换；新节点放在 first 链的最前面
            bin_count = 2
            for n in b.nodes:
                if n.hash == h and n.key == key:
                    n.value = value
                    return
            b.nodes.insert(0, _Node(h, key, value))
        self._add_count(bin_count)

    def _init_table(self) -> None:
        n = self.size_ctl if self.size_ctl > 0 else 16
        self.bins = [None] * n
        self.size_ctl = n - (n >> 2)

    def _add_count(self, check: int) -> None:
        """计数加一后，元素数达到 sizeCtl 时扩容，直到低于阈值。"""
        self.count += 1
        if check < 0:
            return
        while self.count >= self.size_ctl and len(self.bins) < _MAXIMUM_CAPACITY:
            self._transfer()

    def _treeify_bin(self, index: int) -> None:
        """表长不足 64 时改为 tryPresize(n << 1)，否则把链表换成 TreeBin（顺序不变）。"""
        n = len(self.bins)
        if n < _MIN_TREEIFY_CAPACITY:
            self._try_presize(n << 1)
            return
        b = self.bins[index]
        if b is not None:
            b.tree = True

    def _try_presize(self, size: int) -> None:
        c = _table_size_for(size + (size >> 1) + 1) if size < _MAXIMUM_CAPACITY >> 1 else _MAXIMUM_CAPACITY
        while c > self.size_ctl and len(self.bins) < _MAXIMUM_CAPACITY:
            self._transfer()

    def _transfer(self) -> None:
        """扩容到两倍：链表按 lastRun 拆分（lastRun 起的尾段保持原序，之前的节点逐个头插，顺序反转）；
        TreeBin 按原序拆成高低两段，不超过 6 个节点时退回链表。"""
        n = len(self.bins)
        nxt: list[_Bin | None] = [None] * (n << 1)
        for i, b in enumerate(self.bins):
            if b is None:
                continue
            lo: list[_Node] = []
            hi: list[_Node] = []
            if b.tree:
                for x in b.nodes:
                    (hi if x.hash & n else lo).append(x)
                nxt[i] = _new_bin(lo, len(lo) > _UNTREEIFY_THRESHOLD)
                nxt[i + n] = _new_bin(hi, len(hi) > _UNTREEIFY_THRESHOLD)
                continue
            run_bit, last_run = b.nodes[0].hash & n, 0
            for j in range(1, len(b.nodes)):
                bit = b.nodes[j].hash & n
                if bit != run_bit:
                    run_bit, last_run = bit, j
            if run_bit == 0:
                lo = b.nodes[last_run:]
            else:
                hi = b.nodes[last_run:]
            for x in b.nodes[:last_run]:
                (hi if x.hash & n else lo).insert(0, x)
            nxt[i] = _new_bin(lo, False)
            nxt[i + n] = _new_bin(hi, False)
        self.bins = nxt
        self.size_ctl = (n << 1) - (n >> 1)

    def entries(self) -> list[tuple[str, str]]:
        """按 Traverser 的顺序：桶下标从小到大，桶内按 next 链。"""
        return [(_decode(n.key), _decode(n.value)) for b in self.bins if b is not None for n in b.nodes]


def _new_bin(nodes: list[_Node], tree: bool) -> _Bin | None:
    return _Bin(nodes, tree) if nodes else None
