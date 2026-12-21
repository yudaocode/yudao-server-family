"""管理后台 - 认证，对应 Java AuthController。类上没有 @TenantIgnore：免登录接口也要求租户。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from app.framework.common.util.text import has_text
from app.framework.security import AUTHENTICATED, PERMIT_ALL
from app.framework.web.params import required_int
from app.framework.web.request import Params, bind_json, client_ip, request_param, user_agent
from app.framework.web.result import success
from app.framework.web.routing import RouteGroup
from app.framework.web.security import data_scope, login_user, obtain_token, operate_request, tenant_scope
from app.system.auth.schemas import (
    AuthLoginReqVO,
    AuthLoginRespVO,
    AuthPermissionInfoRespVO,
    AuthQrcodeConfirmReqVO,
    AuthQrcodeCreateRespVO,
    AuthQrcodePollReqVO,
    AuthQrcodePollRespVO,
    AuthRegisterReqVO,
    AuthResetPasswordReqVO,
    AuthSmsLoginReqVO,
    AuthSmsSendReqVO,
)
from app.system.auth.service import AdminAuthService, Client
from app.system.social.schemas import AuthSocialLoginReqVO


def client_of(request: Request) -> Client:
    """请求方信息；请求带有效令牌时记下登录用户，作为审计字段的操作人。"""
    user = login_user(request)
    return Client(ip=client_ip(request), user_agent=user_agent(request), operator=user.id if user else None)


def register(routes: RouteGroup, service: AdminAuthService) -> None:
    @routes.route(
        "POST",
        "/system/auth/login",
        PERMIT_ALL,
        summary="使用账号密码登录",
        body=AuthLoginReqVO,
        result=AuthLoginRespVO,
    )
    async def login(request: Request) -> Response:
        req = await bind_json(request, AuthLoginReqVO)
        scope = await tenant_scope(request)
        return success(await service.login(scope, client_of(request), req))

    @routes.route(
        "POST",
        "/system/auth/logout",
        PERMIT_ALL,
        summary="登出系统",
        optional_token=True,
        result=bool,
        query={"token": str | None},
    )
    async def logout(request: Request) -> Response:
        """令牌不存在也返回 true。令牌取自 Authorization 请求头，或 token 参数（查询串、表单体）。"""
        token = await obtain_token(request)
        if has_text(token):
            assert token is not None
            scope = await tenant_scope(request)
            await service.logout(scope, client_of(request), token)
        return success(True)

    @routes.route(
        "POST",
        "/system/auth/refresh-token",
        PERMIT_ALL,
        summary="刷新令牌",
        result=AuthLoginRespVO,
        query={"refreshToken": str},
    )
    async def refresh_token(request: Request) -> Response:
        """refreshToken 可放查询串或表单。"""
        refresh = await request_param(request, "refreshToken")
        scope = await tenant_scope(request)
        return success(await service.refresh_token(scope, client_of(request), refresh))

    @routes.route(
        "GET",
        "/system/auth/social-auth-redirect",
        PERMIT_ALL,
        summary="社交授权的跳转",
        result=str,
        query={"type": int, "redirectUri": str},
    )
    async def social_auth_redirect(request: Request) -> Response:
        """AuthController#socialLogin：type、redirectUri 都必填。"""
        params = await Params.of(request)
        social_type = required_int(params, "type")
        redirect_uri = params.required_string("redirectUri")
        scope = await tenant_scope(request)
        return success(await service.social_authorize_url(scope, social_type, redirect_uri))

    @routes.route(
        "POST",
        "/system/auth/social-login",
        PERMIT_ALL,
        summary="社交快捷登录，使用 code 授权码",
        body=AuthSocialLoginReqVO,
        result=AuthLoginRespVO,
    )
    async def social_login(request: Request) -> Response:
        """AuthController#socialQuickLogin。"""
        req = await bind_json(request, AuthSocialLoginReqVO)
        scope = await tenant_scope(request)
        return success(await service.social_login(scope, client_of(request), req))

    @routes.route(
        "POST", "/system/auth/send-sms-code", PERMIT_ALL, summary="发送手机验证码", body=AuthSmsSendReqVO, result=bool
    )
    async def send_sms_code(request: Request) -> Response:
        """AuthController#sendLoginSmsCode。"""
        req = await bind_json(request, AuthSmsSendReqVO)
        scope = await tenant_scope(request)
        await service.send_sms_code(scope, client_of(request), req)
        return success(True)

    @routes.route(
        "POST",
        "/system/auth/sms-login",
        PERMIT_ALL,
        summary="使用短信验证码登录",
        body=AuthSmsLoginReqVO,
        result=AuthLoginRespVO,
    )
    async def sms_login(request: Request) -> Response:
        req = await bind_json(request, AuthSmsLoginReqVO)
        scope = await tenant_scope(request)
        return success(await service.sms_login(scope, client_of(request), req))

    @routes.route(
        "POST", "/system/auth/reset-password", PERMIT_ALL, summary="重置密码", body=AuthResetPasswordReqVO, result=bool
    )
    async def reset_password(request: Request) -> Response:
        req = await bind_json(request, AuthResetPasswordReqVO)
        scope = await tenant_scope(request)
        await service.reset_password(scope, client_of(request), operate_request(request), req)
        return success(True)

    @routes.route(
        "POST", "/system/auth/register", PERMIT_ALL, summary="注册用户", body=AuthRegisterReqVO, result=AuthLoginRespVO
    )
    async def register_user(request: Request) -> Response:
        """AuthController#register。请求带有效令牌时数据权限按该用户（影响租户账号额度的计数）。"""
        req = await bind_json(request, AuthRegisterReqVO)
        scope, data = await tenant_scope(request), await data_scope(request)
        return success(await service.register(scope, data, client_of(request), req))

    @routes.route(
        "POST", "/system/auth/create-qrcode", PERMIT_ALL, summary="生成扫码登录二维码", result=AuthQrcodeCreateRespVO
    )
    async def create_qrcode(request: Request) -> Response:
        """AuthController#createAuthQrcode（访问日志不记请求与响应）。"""
        scope = await tenant_scope(request)
        return success(await service.create_auth_qrcode(scope))

    @routes.route(
        "POST",
        "/system/auth/confirm-qrcode",
        AUTHENTICATED,
        summary="手机确认扫码登录",
        body=AuthQrcodeConfirmReqVO,
        result=bool,
    )
    async def confirm_qrcode(request: Request) -> Response:
        """AuthController#confirmAuthQrcode：未登录先于参数校验。"""
        req = await bind_json(request, AuthQrcodeConfirmReqVO)
        scope = await tenant_scope(request)
        user = login_user(request)
        assert user is not None and req.qrcode_id is not None
        await service.confirm_auth_qrcode(scope, req.qrcode_id, user.id)
        return success(True)

    @routes.route(
        "POST",
        "/system/auth/qrcode-login",
        PERMIT_ALL,
        summary="电脑轮询领取扫码登录结果",
        body=AuthQrcodePollReqVO,
        result=AuthQrcodePollRespVO,
    )
    async def qrcode_login(request: Request) -> Response:
        """AuthController#qrcodeLogin（访问日志不记请求与响应）。"""
        req = await bind_json(request, AuthQrcodePollReqVO)
        scope = await tenant_scope(request)
        return success(await service.qrcode_login(scope, client_of(request), req))

    @routes.route(
        "GET",
        "/system/auth/get-permission-info",
        AUTHENTICATED,
        summary="获取登录用户的权限信息",
        result=AuthPermissionInfoRespVO,
    )
    async def get_permission_info(request: Request) -> Response:
        """用户不存在时 data 为 null。"""
        scope = await tenant_scope(request)
        user = login_user(request)
        assert user is not None
        return success(await service.get_permission_info(scope, user.id))
