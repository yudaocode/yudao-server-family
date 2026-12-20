"""`framework.common.util.properties` 与 JDK 17.0.17 实跑结果的对照（探针与输入原样复制自 Go 参照
`go/internal/framework/javaprops/testdata`）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.framework.common.util import properties

FIXTURES = Path(__file__).parent / "fixtures" / "javaprops"


def _unescape(text: str) -> str:
    """还原探针的转义：`\\\\` 与 `\\uXXXX`（UTF-16 码元）。"""
    units: list[int] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c != "\\":
            data = c.encode("utf-16-le")
            units.extend(int.from_bytes(data[k : k + 2], "little") for k in range(0, len(data), 2))
            i += 1
            continue
        if text[i + 1] == "\\":
            units.append(ord("\\"))
            i += 2
            continue
        units.append(int(text[i + 2 : i + 6], 16))
        i += 6
    return b"".join(u.to_bytes(2, "little") for u in units).decode("utf-16-le", "replace")


def _expected() -> dict[str, list[tuple[str, str]]]:
    result: dict[str, list[tuple[str, str]]] = {}
    for line in (FIXTURES / "expected.tsv").read_text(encoding="utf-8").split("\n"):
        if not line:
            continue
        name, key, value = line.split("\t", 2)
        assert key != "!ORDER", f"{name}：Java forEach 与 entrySet 顺序不同"
        if key == "!ERROR":
            result.setdefault(name, []).append((key, value))
            continue
        result.setdefault(name, []).append((_unescape(key), _unescape(value)))
    return result


EXPECTED = _expected()
INPUTS = sorted((FIXTURES / "inputs").iterdir())


def test_fixture_counts() -> None:
    assert len(INPUTS) == 28
    assert len(EXPECTED) == 26


@pytest.mark.parametrize("path", INPUTS, ids=lambda p: p.name)
def test_matches_java(path: Path) -> None:
    """输入有 Redis 7.4、6.0 的 INFO 与 INFO commandstats 原文、语法边界，以及按 spread(hash) 构造的桶冲突
    （树化、表长不足 64 时的 tryPresize、TreeBin 拆分与退回链表、同键覆盖）。空文件、只有注释的文件没有行。"""
    text = path.read_bytes().decode("utf-8", "replace")
    want = EXPECTED.get(path.name, [])
    if len(want) == 1 and want[0][0] == "!ERROR":
        with pytest.raises(properties.MalformedUnicodeError):
            properties.load(text)
        return
    assert properties.load(text) == want


def _keys() -> list[str]:
    """「Aa」「BB」的 hashCode 相同：四段组合出 16 个同哈希的键。"""
    return ["".join("BB" if i >> bit & 1 else "Aa" for bit in range(3, -1, -1)) for i in range(16)]


def test_table_shape() -> None:
    """直接检查几处容易写错的模拟：初始表长、tryPresize 的跳跃与 lastRun 拆分。"""
    table = properties._Table()
    assert table.size_ctl == 16

    def put(key: str) -> None:
        table.put(tuple(properties._encode(key)), ())

    put("a")
    assert (len(table.bins), table.size_ctl) == (16, 12)
    keys = _keys()
    # 前 8 个追加后链表长 8；再覆盖第 1 个不扩容（binCount 为 1）
    for key in keys[:8]:
        put(key)
    put(keys[0])
    assert (len(table.bins), table.count) == (16, 9)
    # 第 9 个追加时 binCount 为 8，表长 16 时 tryPresize(32) 一路扩到 128（c = tableSizeFor(49) = 64）
    put(keys[8])
    assert (len(table.bins), table.size_ctl) == (128, 96)
    # 表长已到 64 以上：第 10 个先追加到链表末尾，再整条转成 TreeBin（顺序不变）；之后的新键放在 first 链最前面
    put(keys[9])
    index = (len(table.bins) - 1) & properties._spread(properties._hash_code(tuple(properties._encode(keys[0]))))
    b = table.bins[index]
    assert b is not None and b.tree
    assert properties._decode(b.nodes[0].key) == keys[0]
    assert properties._decode(b.nodes[-1].key) == keys[9]
    put(keys[10])
    assert properties._decode(b.nodes[0].key) == keys[10]


def test_hash_code_matches_java() -> None:
    # "Aa".hashCode() == "BB".hashCode() == 2112；超出 int 的部分按 32 位回绕
    assert properties._hash_code(tuple(properties._encode("Aa"))) == 2112
    assert properties._hash_code(tuple(properties._encode("BB"))) == 2112
    # "polygenelubricants".hashCode() == Integer.MIN_VALUE
    assert properties._hash_code(tuple(properties._encode("polygenelubricants"))) == 0x80000000


def test_lone_surrogate_replaced() -> None:
    assert properties.load("k=\\ud800x") == [("k", chr(0xFFFD) + "x")]
