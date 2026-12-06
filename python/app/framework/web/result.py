"""统一响应 CommonResult：`{code, data, msg}`，字段顺序与 Jackson 输出一致；成功 code 为 0、msg 为空串。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from starlette.responses import Response

from app.framework.web.encoding import dumps


class RespModel(BaseModel):
    """响应模型的公共基类：camelCase 别名、空值照常输出 null，字段按声明顺序输出。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class JavaJSONResponse(Response):
    """HTTP 200，`Content-Type: application/json`，按 framework.web.encoding 的线格式序列化。"""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return dumps(content)


def success(data: Any = None) -> JavaJSONResponse:
    return JavaJSONResponse({"code": 0, "data": data, "msg": ""})


def error(code: int, msg: str) -> JavaJSONResponse:
    """错误响应的 data 恒为 null。"""
    return JavaJSONResponse({"code": code, "data": None, "msg": msg})


def raw_json(content: Any) -> JavaJSONResponse:
    """不包 CommonResult 的 JSON（如 AJ-Captcha 的 ResponseModel）。"""
    return JavaJSONResponse(content)
