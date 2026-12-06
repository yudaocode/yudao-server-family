"""响应线格式：Long 边界、毫秒时间戳与显式时区、字段顺序与空值。"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import Field

from app.framework.web.encoding import dumps, epoch_millis
from app.framework.web.result import RespModel

SHANGHAI = ZoneInfo("Asia/Shanghai")


class Sample(RespModel):
    user_id: int
    expires_time: datetime | None
    dept_id: int | None = None
    names: list[str] = Field(default_factory=list)


def test_long_boundary() -> None:
    values = [9007199254740990, 9007199254740991, -9007199254740990, -9007199254740991, 2**63 - 1, True]
    assert json.loads(dumps(values)) == [
        9007199254740990,
        "9007199254740991",
        -9007199254740990,
        "-9007199254740991",
        "9223372036854775807",
        True,
    ]


def test_datetime_is_epoch_millis_in_configured_zone() -> None:
    value = datetime(2026, 12, 6, 8, 0, 0, 123999, tzinfo=SHANGHAI)
    assert epoch_millis(value) == 1796515200123
    assert dumps(value) == b"1796515200123"
    assert epoch_millis(datetime(1969, 12, 31, 23, 59, 59, 999500, tzinfo=ZoneInfo("UTC"))) == -1
    with pytest.raises(ValueError):
        dumps(datetime(2026, 1, 1))


def test_model_uses_camel_case_declaration_order_and_nulls() -> None:
    body = dumps({"code": 0, "data": Sample(user_id=1, expires_time=None), "msg": ""})
    assert body == b'{"code":0,"data":{"userId":1,"expiresTime":null,"deptId":null,"names":[]},"msg":""}'
    assert dumps({"msg": "中文"}) == '{"msg":"中文"}'.encode()
