"""Cron 表达式（Quartz 2.5.2 CronExpression 的移植）的差分测试与手写用例，写法同 Go 参照 `cron_test.go`。"""

import gzip
import time
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.framework.job import CronEvaluationError, CronExpression, CronParseError, cron, is_valid_expression
from app.framework.job.cron import MAX_EXPAND_STEPS, MAX_EXPRESSION_LENGTH, YEAR_BEYOND

TESTDATA = Path(__file__).parent / "testdata"
SHANGHAI = ZoneInfo("Asia/Shanghai")
UTC = ZoneInfo("UTC")


@pytest.fixture(autouse=True)
def fixed_max_year(monkeypatch: pytest.MonkeyPatch) -> None:
    """样本由 Quartz 在 2026 年实跑，类加载时 MAX_YEAR 为 2126。"""
    monkeypatch.setattr(cron, "MAX_YEAR", 2126)


def probe(expression: str, start: int, zone: ZoneInfo) -> str:
    """从起点起连续 5 次触发，格式同样本：INVALID，或以制表符连接的毫秒数，没有下一次时以 END 结尾，异常为 EXC。"""
    try:
        parsed = CronExpression.parse(expression)
    except CronParseError:
        return "INVALID"
    parts: list[str] = []
    at = start
    for _ in range(5):
        try:
            following = parsed.next_after(at, zone)
        except CronEvaluationError:
            return "\t".join([*parts, "EXC"])
        if following is None:
            parts.append("END")
            break
        parts.append(str(following))
        at = following
    return "\t".join(parts)


def read_probe_lines(path: Path) -> Iterator[list[str]]:
    if path.suffix == ".gz":
        text = gzip.decompress(path.read_bytes()).decode("utf-8")
    else:
        text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        if line:
            yield line.split("\t")


def tzdata_matches_jdk(zone: str, info: ZoneInfo) -> bool:
    """本机时区库与 JDK 17.0.17 的 tzdata 是否一致，只检查 Africa/Casablanca（JDK 在 2026-11 为 +01）。"""
    if zone != "Africa/Casablanca":
        return True
    offset = datetime.fromtimestamp(1793487659, info).utcoffset()
    return offset is not None and offset.total_seconds() == 3600


def test_cron_matches_quartz() -> None:
    """9740 条 Quartz 2.5.2 实跑结果：是否有效，以及从起点起连续 5 次触发。"""
    zones: dict[str, ZoneInfo] = {}
    total = valid = skipped = 0
    group_total: Counter[str] = Counter()
    group_run: Counter[str] = Counter()
    failures: list[str] = []
    for fields in read_probe_lines(TESTDATA / "quartz_probe.tsv.gz"):
        sample_id, zone, start_text, expression_hex = fields[:4]
        want = "\t".join(fields[4:])
        total += 1
        group_total[sample_id[0]] += 1
        info = zones.get(zone)
        if info is None:
            info = zones[zone] = ZoneInfo(zone)
        if not tzdata_matches_jdk(zone, info):
            skipped += 1
            continue
        group_run[sample_id[0]] += 1
        expression = bytes.fromhex(expression_hex).decode("utf-8", errors="replace")
        got = probe(expression, int(start_text), info)
        if want != "INVALID":
            valid += 1
        if got != want:
            failures.append(f"{sample_id} {zone} {expression!r} 起点 {start_text}：期望 {want}，实际 {got}")
    assert total == 9740
    assert not failures, f"{len(failures)}/{total - skipped} 条与 Quartz 不一致：\n" + "\n".join(failures[:20])
    assert skipped <= 200
    # 原 4000 条（f 组）必须全部执行；跳过只允许出现在扩展集的夏令时组
    assert group_total["f"] == 4000
    assert group_run["f"] == 4000
    for group in ("r", "m"):
        assert group_run[group] == group_total[group]
    assert valid > 0


def test_year_bound_matches_quartz() -> None:
    """年份与日历边界的 210 条（35 个表达式 × 3 个起点 × 2 个时区），每条由 Quartz 2.5.2 在独立 JVM 实跑。"""
    rows = list(read_probe_lines(TESTDATA / "year_bound_probe.tsv"))
    assert len(rows) == 210
    failures: list[str] = []
    for fields in rows:
        sample_id, zone, start_text, expression_hex = fields[:4]
        want = "\t".join(fields[4:])
        expression = bytes.fromhex(expression_hex).decode("utf-8", errors="replace")
        # 限的是计算量，按本线程的 CPU 时间计，不受主机负载影响
        began = time.thread_time()
        got = probe(expression, int(start_text), ZoneInfo(zone))
        elapsed = time.thread_time() - began
        if got != want or elapsed > 2:
            failures.append(f"{sample_id} {zone} {expression!r}：期望 {want}，实际 {got}，CPU 耗时 {elapsed:.2f} 秒")
    assert not failures, "\n".join(failures[:20])


def shanghai_ms(*args: int) -> int:
    return int(datetime(*args, tzinfo=SHANGHAI).timestamp() * 1000)


def shanghai_text(millis: int | None) -> str:
    assert millis is not None
    return datetime.fromtimestamp(millis / 1000, SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")


@pytest.mark.parametrize(
    ("expression", "valid", "first"),
    [
        ("0 0 12 * * ?", True, "2026-12-06 12:00:00"),
        ("0 0 12 * * ? *", True, "2026-12-06 12:00:00"),
        ("0 99 * * * ?", True, "2026-12-06 10:01:00"),  # 99 被当作「*」
        ("0 0 0 ? * MON#3", True, "2026-12-21 00:00:00"),
        ("0 0 0 ? * MONFOO", True, "2026-12-07 00:00:00"),  # 名称之后多余的字符被忽略
        ("0 0 0 ? * mon", True, "2026-12-07 00:00:00"),
        ("0 0 0 ? * jan", False, ""),  # 星期位置不接受月份名
        ("0 0 0 1 jan ? 2027", True, "2027-01-01 00:00:00"),
        ("0 0 0 ? * ſun", True, "2026-12-13 00:00:00"),  # Java toUpperCase：ſ 为 S
        ("0 0 0 1 1 ? 2025", True, ""),
        ("0 0 0 ? ? ?", False, ""),
        ("0 0 0 * * *", False, ""),
        ("0 0 0 * *", False, ""),
        ("0 0 0 L-31 * ?", False, ""),
        ("0 0 0 ? * MON#6", False, ""),
        ("0 0 0 ? * 1#３", True, "2026-12-20 00:00:00"),  # Integer#parseInt 接受全角数字
        ("0 0 0 ? * 2#1#2", False, ""),
        ("0 0 0 ? * 5L,2", False, ""),
        ("", False, ""),
    ],
)
def test_quirks(expression: str, valid: bool, first: str) -> None:
    assert is_valid_expression(expression) is valid
    if not valid:
        with pytest.raises(CronParseError):
            CronExpression.parse(expression)
        return
    if first:
        parsed = CronExpression.parse(expression)
        assert shanghai_text(parsed.next_after(shanghai_ms(2026, 12, 6, 10), SHANGHAI)) == first


def test_past_year_has_no_next() -> None:
    parsed = CronExpression.parse("0 0 0 1 1 ? 2025")
    assert parsed.next_after(shanghai_ms(2026, 12, 6, 10), SHANGHAI) is None


def test_comma_only_field_fails_on_evaluation() -> None:
    """秒字段只有逗号：解析通过（StringTokenizer 跳过空串），计算时取空集合的 first() 抛异常。"""
    parsed = CronExpression.parse(", 0 0 ? * *")
    with pytest.raises(CronEvaluationError):
        parsed.next_after(shanghai_ms(2026, 12, 6, 10), SHANGHAI)


def test_error_messages() -> None:
    """ParseException 的消息与 Java 相同。"""
    cases = {
        "0 0 0 ? * MON#6": "A numeric value between 1 and 5 must follow the '#' option",
        "0 0 0 L-31 * ?": "Offset from last day must be <= 30",
        "0 0 0 * *": "Unexpected end of expression.",
        "0 0 0 * * * * *": "Invalid expression has too many terms",
        "0 0 0 ? ? ?": "'?' can only be specified for Day-of-Month or Day-of-Week.",
        "0 0 0 ? * ?": "'?' can only be specified for Day-of-Month -OR- Day-of-Week.",
        "0 0 0 * * *": "Support for specifying both a day-of-week AND a day-of-month parameter is not implemented.",
        "0 0 0 ? * FOO": "Invalid Day-of-Week value: 'FOO'",
        "60 0 0 * * ?": "Minute and Second values must be between 0 and 59",
        "0 0 0 ? * 1#": "A numeric value between 1 and 5 must follow the '#' option",
    }
    for expression, message in cases.items():
        with pytest.raises(CronParseError) as caught:
            CronExpression.parse(expression)
        assert str(caught.value) == message, expression
    # 其它运行时异常（这里是 charAt 越界）在 Java 里被包成 ParseException
    with pytest.raises(CronParseError) as caught:
        CronExpression.parse("0 0 0 ? * 1-")
    assert str(caught.value) == "Illegal cron expression format (java.lang.StringIndexOutOfBoundsException)"


def next_millis_text(expression: str, start: tuple[int, ...], count: int = 3) -> list[str]:
    parsed = CronExpression.parse(expression)
    return [shanghai_text(t) for t in parsed.next_times(shanghai_ms(*start), count, SHANGHAI)]


def test_last_day_and_weekday_options() -> None:
    assert next_millis_text("0 0 0 L * ?", (2026, 12, 6)) == [
        "2026-12-31 00:00:00",
        "2027-01-31 00:00:00",
        "2027-02-28 00:00:00",
    ]
    assert next_millis_text("0 0 0 L-3 * ?", (2026, 12, 6))[0] == "2026-12-28 00:00:00"
    # 2026-12-31 是周四；2027-01-31 是周日，LW 取周五 29 日
    assert next_millis_text("0 0 0 LW * ?", (2026, 12, 6))[:2] == ["2026-12-31 00:00:00", "2027-01-29 00:00:00"]
    # 15W：2026-02-15 是周日，取周一 16 日
    assert next_millis_text("0 0 0 15W 2 ?", (2026, 1, 1))[0] == "2026-02-16 00:00:00"
    # 2026-12-1 是周二：本月第二个周五是 11 日，最后一个周五是 25 日
    assert next_millis_text("0 0 0 ? * 6#2", (2026, 12, 1))[0] == "2026-12-11 00:00:00"
    assert next_millis_text("0 0 0 ? * 6L", (2026, 12, 1))[0] == "2026-12-25 00:00:00"
    assert next_millis_text("0 0 0 ? * FRIL", (2026, 12, 1))[0] == "2026-12-25 00:00:00"
    assert next_millis_text("0 0 0 ? * L", (2026, 12, 1))[0] == "2026-12-05 00:00:00"  # 周六


def test_steps_and_names() -> None:
    assert next_millis_text("0/20 * * * * ?", (2026, 12, 6, 10), 4) == [
        "2026-12-06 10:00:20",
        "2026-12-06 10:00:40",
        "2026-12-06 10:01:00",
        "2026-12-06 10:01:20",
    ]
    assert next_millis_text("0 0 22-2/2 * * ?", (2026, 12, 6, 10), 4) == [
        "2026-12-06 22:00:00",
        "2026-12-07 00:00:00",
        "2026-12-07 02:00:00",
        "2026-12-07 22:00:00",
    ]
    assert next_millis_text("0 0 0 ? DEC-JAN MON-wed", (2026, 12, 6))[0] == "2026-12-07 00:00:00"
    assert next_millis_text("0 0 0 1 dec,Mar ?", (2026, 12, 6))[:2] == ["2027-03-01 00:00:00", "2027-12-01 00:00:00"]
    with pytest.raises(CronParseError, match="Increment >= 60"):
        CronExpression.parse("*/60 * * * * ?")
    with pytest.raises(CronParseError):
        CronExpression.parse("0 0 0 1/ * ?")


def test_question_mark_exclusive() -> None:
    for expression in ("0 0 0 ? * ?", "0 0 0 1 * 1", "0 0 0 * * *"):
        assert not is_valid_expression(expression)
    for expression in ("0 0 0 ? * 1", "0 0 0 1 * ?"):
        assert is_valid_expression(expression)


def test_dst_gap_and_overlap() -> None:
    """夏令时：开始时跳过的时刻落到切换之后，回拨时重复的时刻只触发一次（取后一次）。"""
    zone = ZoneInfo("America/New_York")
    parsed = CronExpression.parse("0 30 2 * * ?")
    start = int(datetime(2026, 3, 7, 12, tzinfo=zone).timestamp() * 1000)
    times = parsed.next_times(start, 3, zone)
    local = [datetime.fromtimestamp(t / 1000, zone).strftime("%m-%d %H:%M") for t in times]
    # 2026-03-08 的 2:30 不存在：Quartz 设置小时后发现被调整，改设下一小时，再也找不到匹配，整天跳过
    assert local == ["03-09 02:30", "03-10 02:30", "03-11 02:30"]
    # 2026-11-01 回拨，1:30 出现两次：按墙上时间取后一次（06:30 UTC），当天不再触发第二次
    fall_start = int(datetime(2026, 11, 1, 0, tzinfo=zone).timestamp() * 1000)
    overlap = CronExpression.parse("0 30 1 * * ?").next_times(fall_start, 2, zone)
    expected = [datetime(2026, 11, day, 6, 30, tzinfo=UTC).timestamp() * 1000 for day in (1, 2)]
    assert [float(t) for t in overlap] == expected


def test_year_expansion_is_bounded() -> None:
    """Java 展开年份时耗尽 256 MB 堆或数值回绕不终止的表达式，按迭代次数上限报表达式不正确，且快速返回。"""
    for expression in (
        "0 0 0 1 1 ? 1970-2147483647",
        "0 0 0 1 1 ? 2147483640-2147483647",
        "0 0 0 1 1 ? 3001-2147483646",
        "0 0 0 1 1 ? 0-2147483647/2",
        "0 0 0 1 1 ? 1970-2147483646/7",
        "0 0 0 1 1 ? 2147483000-2147483647/1000",
    ):
        began = time.perf_counter()
        assert not is_valid_expression(expression), expression
        assert time.perf_counter() - began < 1, expression
    start = int(datetime(2026, 12, 7, tzinfo=UTC).timestamp() * 1000)
    once_2100 = int(datetime(2100, 1, 1, tzinfo=UTC).timestamp() * 1000)
    for expression, want in {
        "0 0 0 1 1 ? 2147483646": [],
        "0 0 0 1 1 ? 3000-3005,2147483000": [],
        "0 0 0 1 1 ? 2100,2999-3001": [once_2100],  # 2999 也大于 MAX_YEAR（2126），到那一年即返回 None
    }.items():
        parsed = CronExpression.parse(expression)
        assert parsed.years.last() == YEAR_BEYOND
        assert all(value <= YEAR_BEYOND for value in parsed.years.values)
        assert parsed.next_times(start, 5, UTC) == want, expression


def years(count: int) -> str:
    return ",".join(["1970-2999"] * count)  # 每段 1030 次


def test_expansion_budget_is_cumulative() -> None:
    """预算按整个表达式累计：每段都远在上限内，合计超过 2^20 次同样拒绝；合计不超过时照常解析。"""
    rejected = {
        "年份 1100 段（1,133,000 次）": "0 0 0 1 1 ? " + years(1100),
        "秒 310 段加年份 1000 段": ",".join(["0-59"] * 310) + " 0 0 1 1 ? " + years(1000),
        "LW 21 个加年份 1018 段": "0 0 0 " + ",".join(["LW"] * 21) + " * ? " + years(1018),
    }
    for label, expression in rejected.items():
        began = time.perf_counter()
        assert not is_valid_expression(expression), label
        assert time.perf_counter() - began < 30, label
    under = CronExpression.parse("0 0 0 1 1 ? " + years(1000))  # 1,030,000 次加其它字段
    assert len(under.years.values) == 1030
    assert under.expand_steps <= MAX_EXPAND_STEPS
    exact = CronExpression.parse("0 0 0 " + ",".join(["LW"] * 20) + " * ? " + years(1018))
    assert exact.expand_steps == MAX_EXPAND_STEPS  # 恰好 2^20 次照常解析


def test_expansion_budget_covers_calendar_branches() -> None:
    """「L」「W」「#」等日历取值不经 add_to_set，同样每个计入展开预算，与普通的单个取值相同。"""

    def steps(expression: str) -> int:
        return CronExpression.parse(expression).expand_steps

    for token in ("L", "L-3", "LW", "L-3W", "15W"):
        assert steps(f"0 0 0 {token} * ?") == steps("0 0 0 1 * ?")
        assert steps(f"0 0 0 {token},{token} * ?") == steps("0 0 0 1,1 * ?")
    for token in ("5L", "5#2", "L", "FRIL", "MON#2"):
        assert steps(f"0 0 0 ? * {token}") == steps("0 0 0 ? * 5")


def test_length_is_bounded() -> None:
    """超过 64 KiB 的表达式不分词、按不正确拒绝且快速返回；恰好等于上限的照常解析。"""
    base = "0 0 0 * * ?"
    padded = base + " " * (MAX_EXPRESSION_LENGTH - len(base))
    assert is_valid_expression(padded)
    began = time.perf_counter()
    assert not is_valid_expression(padded + " ")
    assert not is_valid_expression("0 0 0 * * ?," + "1," * 100_000)
    assert not is_valid_expression("é" * (MAX_EXPRESSION_LENGTH // 2 + 1))  # 按 UTF-8 字节数
    assert time.perf_counter() - began < 1


def test_next_times_stops_without_more() -> None:
    parsed = CronExpression.parse("0/10 * * * * ?")
    start = int(datetime(2026, 12, 6, 10, 0, 3, 500_000, tzinfo=UTC).timestamp() * 1000)
    times = parsed.next_times(start, 3, UTC)
    assert [datetime.fromtimestamp(t / 1000, UTC).second for t in times] == [10, 20, 30]
    assert all(t % 1000 == 0 for t in times)
    once = CronExpression.parse("0 0 0 1 1 ? 2027")
    assert len(once.next_times(start, 5, UTC)) == 1
