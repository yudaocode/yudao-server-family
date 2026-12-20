"""Redis 监控：Java `RedisController#getRedisMonitorInfo` 与 `RedisConvert#build`。

规则同 Go 参照 `internal/infra/redis`。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis

from app.framework.common.util import properties
from app.framework.web.result import RespModel

_LONG_TEXT = re.compile(r"[+-]?[0-9]+")
_LONG_MIN, _LONG_MAX = -(1 << 63), (1 << 63) - 1


class CommandStatRespVO(RespModel):
    command: str
    calls: int
    usec: int


class RedisMonitorRespVO(RespModel):
    """管理后台 - Redis 监控信息 Response VO。info 是 Properties：键值都是字符串，按底层 ConcurrentHashMap 的遍历顺序
    输出（`framework.common.util.properties`）。"""

    info: dict[str, str]
    db_size: int
    command_stats: list[CommandStatRespVO]


class CommandStatsError(ValueError):
    """`Long#valueOf` 的 NumberFormatException，按系统异常。"""


def _raw_text(response: Any, **_: Any) -> Any:
    return response


class RedisMonitorService:
    def __init__(self, client: Redis) -> None:
        # 与应用共用连接池；INFO 不经 redis-py 解析成字典，取原文按 Properties#load 解析（Spring Data Redis 同样）
        self._client = Redis(connection_pool=client.connection_pool)
        self._client.set_response_callback("INFO", _raw_text)

    async def get_monitor_info(self) -> RedisMonitorRespVO:
        """依次执行 INFO、DBSIZE、INFO commandstats，任何一步失败按系统异常。"""
        info = properties.load(await self._info())
        db_size = int(await self._client.dbsize())
        stats = properties.load(await self._info("commandstats"))
        return RedisMonitorRespVO(info=dict(info), db_size=db_size, command_stats=build_command_stats(stats))

    async def _info(self, *section: str) -> str:
        # 不用 Redis#info：它按字节读取再经 decode_info 处理；这里按连接的 UTF-8 解码取原文，结果走上面登记的回调
        execute: Callable[..., Awaitable[Any]] = self._client.execute_command
        text = await execute("INFO", *section)
        if not isinstance(text, str):
            raise TypeError("INFO 的响应不是文本")
        return text


def build_command_stats(stats: list[tuple[str, str]]) -> list[CommandStatRespVO]:
    """`RedisConvert#build`：按 Properties 的遍历顺序，command 取键里 `cmdstat_` 之后的部分（没有时为空串），
    calls、usec 取值里 `calls=`、`usec=` 到其后第一个逗号之间的文本按 `Long#valueOf` 解析；取不到或不是整数时
    NumberFormatException，按系统异常。"""
    return [
        CommandStatRespVO(
            command=_sub_after(key, "cmdstat_"),
            calls=_long_value_of(_sub_between(value, "calls=", ",")),
            usec=_long_value_of(_sub_between(value, "usec=", ",")),
        )
        for key, value in stats
    ]


def _sub_after(text: str, separator: str) -> str:
    """hutool `StrUtil#subAfter(str, separator, false)`：第一次出现之后的部分，找不到为空串（hutool 另判「分隔符位于
    最后一个字符」，只对单字符分隔符有意义）。"""
    pos = text.find(separator)
    return "" if pos < 0 else text[pos + len(separator) :]


def _sub_between(text: str, before: str, after: str) -> str | None:
    """hutool `StrUtil#subBetween`：before 第一次出现之后、到其后第一个 after 之前；任一找不到为 None。"""
    start = text.find(before)
    if start < 0:
        return None
    start += len(before)
    end = text.find(after, start)
    return None if end < 0 else text[start:end]


def _long_value_of(text: str | None) -> int:
    """`Long#valueOf(String)`：可带 `+`、`-` 号的十进制，溢出或含其它字符时 NumberFormatException。Java
    `Character#digit` 还接受其它文字的数字，Redis 的统计只有 ASCII 数字，不处理。"""
    if text is None:
        raise CommandStatsError("NumberFormatException: Cannot parse null string: null")
    if _LONG_TEXT.fullmatch(text):
        value = int(text)
        if _LONG_MIN <= value <= _LONG_MAX:
            return value
    raise CommandStatsError('NumberFormatException: For input string: "' + text + '"')
