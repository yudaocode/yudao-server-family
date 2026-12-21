"""`java.util.GregorianCalendar` 的宽松换算与 `ZoneInfo` 墙上时间偏移的可观察行为。

`set` 只记下字段，`get`、`getTime` 时按全部字段算出时刻（月份、日、时、分、秒溢出时进位），再从时刻回算字段。
墙上时间的偏移取「最后一个『切换时刻 + 切换后偏移 <= 墙上时间』的切换后偏移」：夏令时开始时跳过的时刻按切换前的
偏移解释（落到切换之后），回拨时重复的时刻取后一次。两种情形里被选中的偏移都是两个候选（`fold=0`、`fold=1`）里
较小的一个。Quartz 计算的年份都在 1970 之后，不处理儒略历；年份超出 `datetime` 范围时按 400 年周期折回
（远未来）或取最早的偏移（远过去）。

本文件按 OpenJDK 17 的可观察行为独立实现，不含 JDK 源码；与 Go 参照 `calendar.go` 的字段、顺序一致。
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

YEAR = 0
MONTH = 1
DAY_OF_MONTH = 2
HOUR_OF_DAY = 3
MINUTE = 4
SECOND = 5
MILLISECOND = 6
DAY_OF_WEEK = 7

_DAY_MILLIS = 86_400_000
# 1970-01-01 的固定日编号（0001-01-01 为 1，同 Python 的 `date.toordinal`）
_EPOCH_FIXED_DATE = 719_163
# 400 个公历年的毫秒数（146097 天，恰为整数周）
_CYCLE_MILLIS = 146_097 * _DAY_MILLIS
# `datetime` 可表示的墙上时间范围（毫秒，留出一天余量）
_MIN_WALL = (1 - _EPOCH_FIXED_DATE) * _DAY_MILLIS + _DAY_MILLIS
_MAX_WALL = (3_652_059 - _EPOCH_FIXED_DATE) * _DAY_MILLIS - _DAY_MILLIS
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _to_int64(value: int) -> int:
    """Java long 的补码回绕。"""
    return ((value + (1 << 63)) & ((1 << 64) - 1)) - (1 << 63)


def _wall_to_datetime(wall: int) -> datetime:
    days, millis_of_day = divmod(wall, _DAY_MILLIS)
    base = datetime.fromordinal(days + _EPOCH_FIXED_DATE)
    seconds = millis_of_day // 1000
    return base.replace(hour=seconds // 3600, minute=seconds // 60 % 60, second=seconds % 60)


def _fold_wall(wall: int) -> int:
    """把超出 `datetime` 范围的墙上时间折回范围内（远未来按 400 年周期，远过去取范围起点）。"""
    if wall < _MIN_WALL:
        return _MIN_WALL
    if wall > _MAX_WALL:
        # 折回 2400 年之后的第一个周期
        target = (2400 - 1970) * 365 * _DAY_MILLIS
        return wall - ((wall - target) // _CYCLE_MILLIS) * _CYCLE_MILLIS
    return wall


def offset_at_instant(zone: ZoneInfo, millis: int) -> int:
    """UTC 时刻 millis 的总偏移（毫秒）。"""
    # 与墙上时间同量级的范围检查，范围外折回；偏移不超过一天
    folded = _fold_wall(millis)
    local = (_EPOCH + timedelta(milliseconds=folded)).astimezone(zone)
    offset = local.utcoffset()
    assert offset is not None
    return (offset.days * 86400 + offset.seconds) * 1000


def offset_at_wall(zone: ZoneInfo, wall: int) -> int:
    """墙上时间 wall（按 UTC 解释的毫秒）对应的总偏移（毫秒），规则见模块说明。"""
    naive = _wall_to_datetime(_fold_wall(wall))
    first = naive.replace(tzinfo=zone, fold=0).utcoffset()
    second = naive.replace(tzinfo=zone, fold=1).utcoffset()
    assert first is not None
    assert second is not None
    chosen = min(first, second)
    return (chosen.days * 86400 + chosen.seconds) * 1000


def _civil_from_days(days: int) -> tuple[int, int, int]:
    """1970-01-01 起的天数 → 公历（年、月 1 起、日），任意范围的整数运算。"""
    z = days + 719_468
    era = z // 146_097
    doe = z - era * 146_097
    yoe = (doe - doe // 1460 + doe // 36_524 - doe // 146_096) // 365
    year = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    day = doy - (153 * mp + 2) // 5 + 1
    month = mp + 3 if mp < 10 else mp - 9
    if month <= 2:
        year += 1
    return year, month, day


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _fixed_date_of(year: int, month: int) -> int:
    """公历 year 年 month（1 起）月 1 日的固定日编号。"""
    prev = year - 1
    days = 365 * prev + prev // 4 - prev // 100 + prev // 400 + (367 * month - 362) // 12
    if month > 2:
        days -= 1 if _is_leap(year) else 2
    return days + 1


class GregorianCalendar:
    """宽松模式的 GregorianCalendar：字段为年、月（0 起）、日、时、分、秒、毫秒。"""

    __slots__ = ("_dirty", "_fields", "_millis", "_zone")

    def __init__(self, zone: ZoneInfo, millis: int = 0) -> None:
        self._zone = zone
        self._fields = [0] * 7
        self._millis = 0
        self._dirty = False
        self.set_time_in_millis(millis)

    def set_time_in_millis(self, millis: int) -> None:
        self._millis = millis
        local = millis + offset_at_instant(self._zone, millis)
        days, millis_of_day = divmod(local, _DAY_MILLIS)
        year, month, day = _civil_from_days(days)
        seconds, milli = divmod(millis_of_day, 1000)
        self._fields = [year, month - 1, day, seconds // 3600, seconds // 60 % 60, seconds % 60, milli]
        self._dirty = False

    def set(self, field: int, value: int) -> None:
        self._fields[field] = value
        self._dirty = True

    def _complete(self) -> None:
        if self._dirty:
            self.set_time_in_millis(self._compute_time())

    def get(self, field: int) -> int:
        self._complete()
        if field == DAY_OF_WEEK:
            local = self._millis + offset_at_instant(self._zone, self._millis)
            return (local // _DAY_MILLIS + 4) % 7 + 1  # 1970-01-01 是星期四；Calendar.SUNDAY = 1
        return self._fields[field]

    def get_time_in_millis(self) -> int:
        return self._compute_time() if self._dirty else self._millis

    def _compute_time(self) -> int:
        """`GregorianCalendar#computeTime` 的宽松换算。"""
        fields = self._fields
        year = fields[YEAR]
        month = fields[MONTH]
        year += month // 12
        month %= 12
        fixed_date = _fixed_date_of(year, month + 1) + fields[DAY_OF_MONTH] - 1
        # 整数运算与 Java long 一样按补码溢出：小时等字段取 int 的极值时，每次换算都会再移动一大段，
        # 直到回绕成很大的正年份（Calendar.YEAR 大于 2999，getTimeAfter 随即结束）
        time_of_day = _to_int64(
            ((fields[HOUR_OF_DAY] * 60 + fields[MINUTE]) * 60 + fields[SECOND]) * 1000 + fields[MILLISECOND]
        )
        # Java 的 long 除法向零取整，随后把负的时刻借位回前一天，结果与向下取整相同
        fixed_date = _to_int64(fixed_date + time_of_day // _DAY_MILLIS)
        time_of_day %= _DAY_MILLIS
        wall = _to_int64((fixed_date - _EPOCH_FIXED_DATE) * _DAY_MILLIS + time_of_day)
        return _to_int64(wall - offset_at_wall(self._zone, wall))
