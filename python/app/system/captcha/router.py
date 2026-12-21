"""管理后台 - 验证码，对应 Java CaptchaController（@PermitAll + @TenantIgnore）。返回 AJ-Captcha 原生的
ResponseModel `{repCode, repMsg, repData, success}`，不包 CommonResult。引擎在 framework.captcha。"""

from __future__ import annotations

from typing import Annotated, Any

from starlette.requests import Request
from starlette.responses import Response

from app.framework.captcha.engine import CaptchaEngine, Generated, RepError
from app.framework.security import PERMIT_ALL_TENANT_IGNORE
from app.framework.web.request import Int32, Int64, ReqModel, decode_json
from app.framework.web.result import raw_json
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


def captcha_vo(**values: Any) -> dict[str, Any]:
    """AJ CaptchaVO 的输出：字段顺序与 Java 声明一致，未设置的为 null，result 默认 false。"""
    fields = (
        "captchaId",
        "projectCode",
        "captchaType",
        "captchaOriginalPath",
        "captchaFontType",
        "captchaFontSize",
        "secretKey",
        "originalImageBase64",
        "point",
        "jigsawImageBase64",
        "wordList",
        "pointList",
        "pointJson",
        "token",
        "result",
        "captchaVerification",
        "clientUid",
        "ts",
        "browserInfo",
    )
    vo: dict[str, Any] = dict.fromkeys(fields)
    vo["result"] = False
    vo.update(values)
    return vo


def failure(rep: RepError) -> Response:
    return raw_json({"repCode": rep.code, "repMsg": rep.msg, "repData": None, "success": False})


def register(routes: RouteGroup, engine: CaptchaEngine) -> None:
    @routes.route("POST", "/system/captcha/get", PERMIT_ALL_TENANT_IGNORE, summary="获得验证码", body=CaptchaReqVO)
    async def get(request: Request) -> Response:
        """一次部署只启用一种类型（aj.captcha.type），请求里的 captchaType 不参与分发。"""
        await decode_json(request, CaptchaReqVO)
        generated = await engine.get()
        if isinstance(generated, RepError):
            return failure(generated)
        assert isinstance(generated, Generated)
        data = captcha_vo(
            secretKey=generated.secret_key,
            originalImageBase64=generated.original_image_base64,
            jigsawImageBase64=generated.jigsaw_image_base64,
            wordList=list(generated.word_list) if generated.word_list is not None else None,
            token=generated.token,
        )
        return raw_json({"repCode": "0000", "repMsg": None, "repData": data, "success": True})

    @routes.route("POST", "/system/captcha/check", PERMIT_ALL_TENANT_IGNORE, summary="校验验证码", body=CaptchaReqVO)
    async def check(request: Request) -> Response:
        """成功时回显请求并置 result=true，清空 browserInfo 与 clientUid（resetClientFlag）。
        单一类型模式没有前置的 token 判空：token 为 null 时按 `RUNNING:CAPTCHA:null` 查不到处理。"""
        req = await decode_json(request, CaptchaReqVO)
        rep = await engine.check(req.token if req.token is not None else "null", req.point_json)
        if rep is not None:
            return failure(rep)
        echo = captcha_vo(
            captchaId=req.captcha_id,
            projectCode=req.project_code,
            captchaType=req.captcha_type,
            captchaOriginalPath=req.captcha_original_path,
            captchaFontType=req.captcha_font_type,
            captchaFontSize=req.captcha_font_size,
            secretKey=req.secret_key,
            originalImageBase64=req.original_image_base64,
            jigsawImageBase64=req.jigsaw_image_base64,
            pointJson=req.point_json,
            token=req.token,
            result=True,
            captchaVerification=req.captcha_verification,
            ts=req.ts,
        )
        return raw_json({"repCode": "0000", "repMsg": None, "repData": echo, "success": True})
