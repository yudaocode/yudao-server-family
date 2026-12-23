"""统一响应 CommonResult：`{code, data, msg}`；成功 code 为 0、msg 为空串。

Java 的字段顺序是 code、msg、data，JSON 对象不分先后，不对齐。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from app.framework.web.apilog import record_result
from app.framework.web.encoding import dumps


class RespModel(BaseModel):
    """响应模型的公共基类：camelCase 别名、空值照常输出 null，字段按声明顺序输出。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class WireJSONResponse(Response):
    """HTTP 200，`Content-Type: application/json`，按 framework.web.encoding 的线格式序列化。"""

    media_type = "application/json"
    # CommonResult 的 code、msg（raw_json 没有）：写出时交给 API 访问日志（GlobalResponseBodyHandler）
    common_result: tuple[int, str] | None = None

    def render(self, content: Any) -> bytes:
        return dumps(content)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.common_result is not None:
            record_result(scope, *self.common_result)
        await super().__call__(scope, receive, send)


def common_result(code: int, data: Any, msg: str) -> WireJSONResponse:
    response = WireJSONResponse({"code": code, "data": data, "msg": msg})
    response.common_result = (code, msg)
    return response


def success(data: Any = None) -> WireJSONResponse:
    return common_result(0, data, "")


def error(code: int, msg: str) -> WireJSONResponse:
    """错误响应的 data 恒为 null。"""
    return common_result(code, None, msg)


def raw_json(content: Any) -> WireJSONResponse:
    """不包 CommonResult 的 JSON（如 AJ-Captcha 的 ResponseModel）。"""
    return WireJSONResponse(content)
