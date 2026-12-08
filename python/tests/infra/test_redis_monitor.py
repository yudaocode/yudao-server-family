"""Redis 监控的统计换算与响应格式（同 Go 参照 `internal/infra/redis/redis_test.go`）。"""

from __future__ import annotations

import pytest

from app.framework.web.encoding import dumps
from app.infra.redis.monitor import CommandStatRespVO, CommandStatsError, RedisMonitorRespVO, build_command_stats


def test_build_command_stats() -> None:
    stats = build_command_stats(
        [
            ("cmdstat_client|setinfo", "calls=2,usec=7,usec_per_call=3.50,rejected_calls=0,failed_calls=0"),
            # Redis 6 没有 rejected_calls：usec 之后仍有逗号
            ("cmdstat_get", "calls=+3,usec=-1,usec_per_call=0.00"),
            # 没有 cmdstat_ 前缀时 command 为空串；usec= 取第一次出现（usec_per_call= 不算）
            ("other", "usec_per_call=9,calls=1,usec=5,"),
        ]
    )
    assert [(s.command, s.calls, s.usec) for s in stats] == [("client|setinfo", 2, 7), ("get", 3, -1), ("", 1, 5)]


@pytest.mark.parametrize(
    "value",
    [
        # 取不到（usec 之后没有逗号）、空串、非数字、溢出
        "calls=1,usec=2",
        "calls=,usec=1,",
        "calls=1x,usec=1,",
        "calls=9223372036854775808,usec=1,",
        "usec=1,",
        # Python int() 接受、Long#valueOf 不接受的写法
        "calls=1_0,usec=1,",
        "calls= 1,usec=1,",
        "calls=+,usec=1,",
        "calls=" + chr(0x0661) + ",usec=1,",
    ],
)
def test_build_command_stats_number_format(value: str) -> None:
    with pytest.raises(CommandStatsError):
        build_command_stats([("cmdstat_x", value)])


def test_long_bounds() -> None:
    stats = build_command_stats([("cmdstat_x", "calls=9223372036854775807,usec=-9223372036854775808,")])
    assert (stats[0].calls, stats[0].usec) == (2**63 - 1, -(2**63))


def test_response_json() -> None:
    body = dumps(
        RedisMonitorRespVO(
            info={"b": '中"<', "a": ""},
            db_size=9007199254740993,
            command_stats=[CommandStatRespVO(command="get", calls=1, usec=2)],
        )
    )
    assert body.decode() == (
        '{"info":{"b":"中\\"<","a":""},"dbSize":"9007199254740993",'
        '"commandStats":[{"command":"get","calls":1,"usec":2}]}'
    )
    assert dumps(RedisMonitorRespVO(info={}, db_size=0, command_stats=[])).decode() == (
        '{"info":{},"dbSize":0,"commandStats":[]}'
    )
