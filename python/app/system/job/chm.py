"""`ConcurrentHashMap<Long, ?>` 的遍历顺序（JDK 17），供 DemoJob 的结果键序使用（Java 的 TenantJobAspect 把各租户的
结果放进 ConcurrentHashMap 再序列化）。移植 Go 参照 `internal/system/job/chm.go`，对照 JDK 17 实跑的 600 组样本
（`tests/system/fixtures/chm_order.tsv`，原样复制自 Go 参照 `internal/system/job/testdata/chm_order.tsv`）。

按 JDK 17 源码模拟：链表尾部追加；放入后链表原有节点数达到 8 且表长不足 64 时 tryPresize(n << 1)，表长已到 64 时转为树
（first 链保持原顺序，之后新节点放在 first 链头部）；元素个数达到 sizeCtl 时 transfer：从高位桶到低位桶，每个桶找出
lastRun 原样搬走，其余节点逐个插到对应新链表的头部；树桶按 first 链顺序拆分。遍历按桶下标升序，桶内按链表（树桶按 first
链）顺序。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

TREEIFY_THRESHOLD = 8
UNTREEIFY_THRESHOLD = 6
MIN_TREEIFY_CAPACITY = 64
MAX_CAPACITY = 1 << 30


@dataclass(slots=True)
class _Node:
    hash: int
    key: int


@dataclass(slots=True)
class _Bin:
    nodes: list[_Node] = field(default_factory=list)
    tree: bool = False


def _spread(key: int) -> int:
    """`Long#hashCode` 后 `(h ^ (h >>> 16)) & HASH_BITS`。"""
    unsigned = key & 0xFFFFFFFFFFFFFFFF
    h = (unsigned ^ (unsigned >> 32)) & 0xFFFFFFFF
    return (h ^ (h >> 16)) & 0x7FFFFFFF


def _table_size_for(c: int) -> int:
    """不小于 c 的 2 的幂。"""
    n = 1
    while n < c and n < MAX_CAPACITY:
        n <<= 1
    return n


class _Map:
    def __init__(self) -> None:
        self.table: list[_Bin] = []
        self.size_ctl = 0
        self.count = 0

    def put(self, key: int) -> None:
        if not self.table:
            self.table = [_Bin() for _ in range(16)]  # initTable：DEFAULT_CAPACITY
            self.size_ctl = 12
        hash_ = _spread(key)
        n = len(self.table)
        index = hash_ & (n - 1)
        bin_ = self.table[index]
        bin_count = 0
        if not bin_.nodes:
            bin_.nodes = [_Node(hash_, key)]
        elif bin_.tree:
            bin_.nodes.insert(0, _Node(hash_, key))  # putTreeVal：新节点成为 first
            bin_count = 2
        else:
            bin_count = len(bin_.nodes)
            bin_.nodes.append(_Node(hash_, key))
        if bin_count >= TREEIFY_THRESHOLD:
            self._treeify_bin(index)
        self._add_count()

    def _treeify_bin(self, index: int) -> None:
        n = len(self.table)
        if n < MIN_TREEIFY_CAPACITY:
            self._try_presize(n << 1)
            return
        self.table[index].tree = True  # TreeBin(hd)：first 链保持链表顺序

    def _try_presize(self, size: int) -> None:
        c = MAX_CAPACITY if size >= MAX_CAPACITY >> 1 else _table_size_for(size + (size >> 1) + 1)
        while self.size_ctl >= 0:
            n = len(self.table)
            if c <= self.size_ctl or n >= MAX_CAPACITY:
                break
            self._transfer()

    def _add_count(self) -> None:
        self.count += 1
        while self.count >= self.size_ctl and len(self.table) < MAX_CAPACITY:
            self._transfer()

    def _transfer(self) -> None:
        n = len(self.table)
        nxt = [_Bin() for _ in range(n << 1)]
        for i in range(n - 1, -1, -1):
            bin_ = self.table[i]
            if not bin_.nodes:
                continue
            lo: list[_Node] = []
            hi: list[_Node] = []
            if bin_.tree:
                for node in bin_.nodes:
                    (lo if node.hash & n == 0 else hi).append(node)
                nxt[i] = _Bin(lo, len(lo) > UNTREEIFY_THRESHOLD)
                nxt[i + n] = _Bin(hi, len(hi) > UNTREEIFY_THRESHOLD)
                continue
            run_bit = bin_.nodes[0].hash & n
            last_run = 0
            for j in range(1, len(bin_.nodes)):
                bit = bin_.nodes[j].hash & n
                if bit != run_bit:
                    run_bit, last_run = bit, j
            if run_bit == 0:
                lo = list(bin_.nodes[last_run:])
            else:
                hi = list(bin_.nodes[last_run:])
            for node in bin_.nodes[:last_run]:
                if node.hash & n == 0:
                    lo.insert(0, node)
                else:
                    hi.insert(0, node)
            nxt[i] = _Bin(lo)
            nxt[i + n] = _Bin(hi)
        self.table = nxt
        self.size_ctl = (n << 1) - (n >> 1)


def concurrent_hash_map_order(keys: Sequence[int]) -> list[int]:
    """`new ConcurrentHashMap<Long, ?>()` 单线程依次 put keys（互不相同）后 keySet 的遍历顺序。"""
    chm = _Map()
    for key in keys:
        chm.put(key)
    return [node.key for bin_ in chm.table for node in bin_.nodes]
