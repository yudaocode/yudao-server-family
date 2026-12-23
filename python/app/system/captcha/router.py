"""管理后台 - 验证码，对应 Java CaptchaController（@PermitAll + @TenantIgnore）。返回 AJ-Captcha 原生的
ResponseModel `{repCode, repMsg, repData, success}`，不包 CommonResult。引擎在 framework.captcha。"""

from __future__ import annotations

from typing import Annotated, Any

from starlette.requests import Request
from starlette.responses import Response

from app.framework.captcha.engine import CaptchaEngine, Generated, RepError
from app.framework.security import PERMIT_ALL_TENANT_IGNORE
from app.framework.web.request import Int32, Int64, ReqModel, decode_json
from app.framework.web.result import RespModel, raw_json
from app.framework.web.routing import RouteGroup


class CaptchaReqVO(ReqModel):
    """AJ CaptchaVO 里会读取的标量字段（point、pointList 等结构字段不读取，未知字段忽略）。"""

    captcha_id: str | None = None
    project_code: str | None = None
    captcha_type: str | None = None
    captcha_original_path: str | None = None
    captcha_font_type: str | None = None
    captcha_font_size: Annotated[int | None, Int32] = None
    secret_key: str | None = None
    original_image_base64: str | None = None
    jigsaw_image_base64: str | None = None
    point_json: str | None = None
    token: str | None = None
    result: bool | None = None
    captcha_verification: str | None = None
    client_uid: str | None = None
    ts: Annotated[int | None, Int64] = None


class CaptchaVO(RespModel):
    """AJ CaptchaVO 的输出：字段顺序与 Java 声明一致，未设置的为 null，result 默认 false。"""

    captcha_id: str | None = None
    project_code: str | None = None
    captcha_type: str | None = None
    captcha_original_path: str | None = None
    captcha_font_type: str | None = None
    captcha_font_size: int | None = None
    secret_key: str | None = None
    original_image_base64: str | None = None
    point: dict[str, Any] | None = None
    jigsaw_image_base64: str | None = None
    word_list: list[str] | None = None
    point_list: list[dict[str, Any]] | None = None
    point_json: str | None = None
    token: str | None = None
    result: bool = False
    captcha_verification: str | None = None
    client_uid: str | None = None
    ts: int | None = None
    browser_info: str | None = None


class ResponseModel(RespModel):
    """AJ ResponseModel，成功时 repCode 为 0000。"""

    rep_code: str = "0000"
    rep_msg: str | None = None
    rep_data: CaptchaVO | None = None
    success: bool = True


def failure(rep: RepError) -> Response:
    return raw_json(ResponseModel(rep_code=rep.code, rep_msg=rep.msg, success=False))


def register(routes: RouteGroup, engine: CaptchaEngine) -> None:
    @routes.route(
        "POST",
        "/system/captcha/get",
        PERMIT_ALL_TENANT_IGNORE,
        summary="获得验证码",
        body=CaptchaReqVO,
        response=ResponseModel,
    )
    async def get(request: Request) -> Response:
        """一次部署只启用一种类型（aj.captcha.type），请求里的 captchaType 不参与分发。"""
        await decode_json(request, CaptchaReqVO)
        generated = await engine.get()
        if isinstance(generated, RepError):
            return failure(generated)
        assert isinstance(generated, Generated)
        data = CaptchaVO(
            secret_key=generated.secret_key,
            original_image_base64=generated.original_image_base64,
            jigsaw_image_base64=generated.jigsaw_image_base64,
            word_list=list(generated.word_list) if generated.word_list is not None else None,
            token=generated.token,
        )
        return raw_json(ResponseModel(rep_data=data))

    @routes.route(
        "POST",
        "/system/captcha/check",
        PERMIT_ALL_TENANT_IGNORE,
        summary="校验验证码",
        body=CaptchaReqVO,
        response=ResponseModel,
    )
    async def check(request: Request) -> Response:
        """成功时回显请求并置 result=true，清空 browserInfo 与 clientUid（resetClientFlag）。
        单一类型模式没有前置的 token 判空：token 为 null 时按 `RUNNING:CAPTCHA:null` 查不到处理。"""
        req = await decode_json(request, CaptchaReqVO)
        rep = await engine.check(req.token if req.token is not None else "null", req.point_json)
        if rep is not None:
            return failure(rep)
        echo = CaptchaVO(
            captcha_id=req.captcha_id,
            project_code=req.project_code,
            captcha_type=req.captcha_type,
            captcha_original_path=req.captcha_original_path,
            captcha_font_type=req.captcha_font_type,
            captcha_font_size=req.captcha_font_size,
            secret_key=req.secret_key,
            original_image_base64=req.original_image_base64,
            jigsaw_image_base64=req.jigsaw_image_base64,
            point_json=req.point_json,
            token=req.token,
            result=True,
            captcha_verification=req.captcha_verification,
            ts=req.ts,
        )
        return raw_json(ResponseModel(rep_data=echo))
