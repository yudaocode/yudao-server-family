"""邮件正文 Jsoup 处理的差分测试：逐字节比对 format_html 与 Jsoup 1.24.1 的实测输出（移植自 Go 参照 jsoup_test.go）。

语料 fixtures/jsoup_cases.tsv.gz 原样复制自 go/internal/system/mail/testdata，生成方式见 Go 参照的测试注释：
手选 2743 个（各状态/插入模式用例、全部 2125 个 HTML5 实体名、深嵌套/超多属性/超长文本等极端用例）、
随机 4000 个（种子 20260722）、变异 2000 个，期望值为 Probe.java 用 Jsoup 1.24.1 的实跑输出。
每行为 base64(输入) TAB base64(输出)，整体 gzip。
"""

from __future__ import annotations

import base64
import gzip
import os
from pathlib import Path

import pytest

from app.system.mail.jsoup import format_html

FIXTURE = Path(__file__).parent / "fixtures" / "jsoup_cases.tsv.gz"
# 用例总数（手选 2743 + 随机 4000 + 变异 2000），文件被截断时测试失败
JSOUP_CASE_COUNT = 8743


def _abbreviate(s: str) -> str:
    limit = 600
    if len(s) > limit:
        s = s[:limit] + "...(截断)"
    return s.replace("\n", "\\n").replace("\r", "\\r").replace("\x00", "\\0")


def _run_cases(path: Path) -> int:
    opener = gzip.open if path.suffix == ".gz" else open
    total = 0
    failures: list[str] = []
    bad = 0
    with opener(path, "rt", encoding="ascii") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            assert len(parts) == 2, f"第 {total + 1} 行格式错误"
            source = base64.b64decode(parts[0]).decode("utf-8")
            want = base64.b64decode(parts[1]).decode("utf-8")
            total += 1
            got = format_html(source)
            if got != want:
                bad += 1
                if bad <= 5:
                    failures.append(
                        f"用例 {total} 不一致\n输入: {_abbreviate(source)}\n期望: {_abbreviate(want)}\n"
                        f"实际: {_abbreviate(got)}"
                    )
    assert bad == 0, f"共 {bad}/{total} 个用例不一致\n" + "\n".join(failures)
    return total


def test_format_html_matches_jsoup() -> None:
    assert _run_cases(FIXTURE) == JSOUP_CASE_COUNT


def test_format_html_extra_corpus() -> None:
    """JSOUP_EXTRA_CASES 指向的额外语料（格式同上，可为未压缩 .tsv），换种子扩大随机语料时临时差分。"""
    extra = os.environ.get("JSOUP_EXTRA_CASES")
    if not extra:
        pytest.skip("未设置 JSOUP_EXTRA_CASES")
    _run_cases(Path(extra))


def test_format_html_lone_surrogates() -> None:
    # 字符引用解出的高低代理项合成补充字符；孤立代理项（含 JSON 来的原始码点）写成 &#x..;，不抛异常
    assert format_html("&#xD800;&#xDC00;") == "\U00010000"
    assert format_html("a&#xD800;b") == "a&#xd800;b"
    assert format_html("x" + chr(0xDFFF) + "<p title='" + chr(0xD83D) + "'>") == 'x&#xdfff;<p title="&#xd83d;"></p>'


def test_format_html_empty_and_deep_nesting() -> None:
    assert format_html("") == ""
    # 超过 Jsoup 的最大嵌套深度 512 时弹出最深的元素；输出迭代进行，不受递归深度限制
    out = format_html("<div>" * 5000 + "x")
    assert out.startswith("<div>" * 500)
    assert "x</div>" in out
