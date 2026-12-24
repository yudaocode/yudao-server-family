"""`Set<Long>` 的 HashSet 遍历顺序与 JSON 列读写（与 Go db.HashSetOrder 的用例一致）。"""

import json
from pathlib import Path

import pytest

from app.framework.common.util.collection import dump_long_set, hash_set_order, parse_long_set, parse_long_set_keep_null


def test_bucket_order_and_dedup() -> None:
    # 容量 16：17 与 1 同在 1 号桶（保持插入顺序），16 在 0 号桶
    assert hash_set_order([17, 1, 16, 1]) == [16, 17, 1]
    assert hash_set_order([]) == []


def test_resize_after_three_quarters() -> None:
    # 容量 16 时 16 与 32 同在 0 号桶，按插入顺序
    assert hash_set_order([16, 32]) == [16, 32]
    # 13 个元素超过 16*0.75，容量扩到 32：32 在 0 号桶、16 在 16 号桶
    values = [16, 32, *range(100, 111)]
    ordered = hash_set_order(values)
    assert ordered.index(32) < ordered.index(16)
    assert sorted(ordered) == sorted(values)


def test_large_and_negative_values_use_long_hash() -> None:
    # Long#hashCode = (int)(v ^ (v >>> 32))：2^32 与 1 的哈希相同，同桶保持插入顺序
    assert hash_set_order([2**32, 1]) == [2**32, 1]
    assert hash_set_order([1, 2**32]) == [1, 2**32]
    # -1 的哈希为 0
    assert hash_set_order([3, -1]) == [-1, 3]


@pytest.mark.parametrize(
    ("text", "expected"), [(None, None), ("", None), (" ", None), ("[]", []), ("[2,1,null,2]", [1, 2])]
)
def test_parse_long_set(text: str | None, expected: list[int] | None) -> None:
    assert parse_long_set(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, None),
        ("[]", []),
        # null 的哈希为 0：在 0 号桶，与 16 同桶时按插入顺序；重复的 null 只留一个
        ("[2,null,1,null]", [None, 1, 2]),
        ("[16,null]", [16, None]),
        ("[null,16]", [None, 16]),
    ],
)
def test_parse_long_set_keep_null(text: str | None, expected: list[int | None] | None) -> None:
    assert parse_long_set_keep_null(text) == expected


def test_parse_rejects_non_array() -> None:
    with pytest.raises(ValueError, match="JSON 数组"):
        parse_long_set('{"a":1}')


SAMPLES = (Path(__file__).parent / "fixtures" / "java_long_set_samples.tsv").read_text(encoding="ascii").splitlines()


@pytest.mark.parametrize("line", SAMPLES)
def test_parse_matches_java(line: str) -> None:
    """样本是固定 Java 9be291b8 的 RoleMapper#selectById 在 H2 上读 data_scope_dept_ids 的结果（Jackson 2.21.4）；套餐
    menu_ids、用户 post_ids 的结果逐条相同。报错时只比较都报错，不比较异常类型。"""
    sample, java = line.split("\t")
    text = json.loads(sample)
    if java.startswith("error "):
        for parse in (parse_long_set, parse_long_set_keep_null):
            with pytest.raises(ValueError):
                parse(text)
        return
    expected = json.loads(java)
    assert parse_long_set_keep_null(text) == expected
    assert parse_long_set(text) == (None if expected is None else [item for item in expected if item is not None])


def test_dump_is_compact_in_hash_order() -> None:
    assert dump_long_set([17, 16, 17]) == "[16,17]"
    assert dump_long_set([]) == "[]"


def test_dump_keeps_one_null_member_in_bucket_zero() -> None:
    """Java HashSet<Long> 收 null（0 号桶，只留一个），JacksonTypeHandler 原样写成 null（公共 E2E 角色、套餐
    null 成员经 Java 9be291b8 双库实跑）。"""
    assert dump_long_set([17, None, 1, None]) == "[null,17,1]"
    assert dump_long_set([None]) == "[null]"
    assert hash_set_order([3, None, 16]) == [None, 16, 3]
