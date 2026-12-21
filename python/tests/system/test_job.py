"""system 定时任务处理器的纯函数部分：ConcurrentHashMap 遍历顺序（JDK 17 实跑 600 组）与 DemoJob 结果的 JSON 写法。"""

from __future__ import annotations

from pathlib import Path

from app.system.job import DemoJob, TokenCleanJob, system_handlers
from app.system.job.chm import concurrent_hash_map_order
from app.system.job.demo import json_string, render_results

_FIXTURE = Path(__file__).parent / "fixtures" / "chm_order.tsv"


def _keys(text: str) -> list[int]:
    return [int(field) for field in text.split()]


def test_concurrent_hash_map_order_matches_jdk17() -> None:
    """样本由 Go 参照的 ChmOrder.java 生成：按编号升序放入，记录 keySet 顺序。"""
    total, mismatched = 0, []
    for line in _FIXTURE.read_text(encoding="utf-8").splitlines():
        keys_text, _, want_text = line.partition("\t")
        keys, want = _keys(keys_text), _keys(want_text)
        total += 1
        if concurrent_hash_map_order(keys) != want:
            mismatched.append(keys)
    assert total == 600
    assert mismatched[:3] == []


def test_json_string_like_jackson() -> None:
    assert json_string('用户数量：3"\\\n\x01\x1f') == '"用户数量：3\\"\\\\\\n\\u0001\\u001F"'


def test_render_results_follows_given_order() -> None:
    assert render_results([2, 1], {1: "用户数量：0", 2: 'a"b'}) == '{"2":"a\\"b","1":"用户数量：0"}'


def test_system_handlers_names() -> None:
    handlers = system_handlers(None)  # type: ignore[arg-type]
    assert [type(handler) for handler in handlers] == [TokenCleanJob, DemoJob]
    assert [handler.name for handler in handlers] == ["tokenCleanJob", "demoJob"]
