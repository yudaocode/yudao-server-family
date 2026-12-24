"""管理端认证，对应 Java AdminAuthServiceImpl 与 AuthController#getPermissionInfo。

失败日志在抛出业务异常前单独提交，后续失败也保留（与 Java 一致）；登录成功时更新最后登录信息、签发令牌、写成功
日志在同一事务里提交（Java 不在事务里，签发失败会留下成功日志，见 python/AGENTS.md「与 Java 的差异」）。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.captcha.engine import CaptchaEngine
from app.framework.common.enums import STATUS_DISABLE, USER_TYPE_ADMIN
from app.framework.common.exception import ServiceException, invalid_param
from app.framework.datapermission import DataScope
from app.framework.db import Database
from app.framework.operatelog import OperateRequest
from app.framework.tenant import TenantScope
from app.system.auth.schemas import (
    AuthLoginReqVO,
    AuthLoginRespVO,
    AuthPermissionInfoRespVO,
    AuthQrcodeCreateRespVO,
    AuthQrcodePollReqVO,
    AuthQrcodePollRespVO,
    AuthRegisterReqVO,
    AuthResetPasswordReqVO,
    AuthSmsLoginReqVO,
    AuthSmsSendReqVO,
    MenuVO,
    UserVO,
)
from app.system.enums import (
    AUTH_LOGIN_BAD_CREDENTIALS,
    AUTH_LOGIN_CAPTCHA_CODE_ERROR,
    AUTH_LOGIN_USER_DISABLED,
    AUTH_MOBILE_NOT_EXISTS,
    AUTH_REGISTER_CAPTCHA_CODE_ERROR,
    AUTH_THIRD_LOGIN_NOT_BIND,
    LOGIN_LOG_TYPE_LOGOUT,
    LOGIN_LOG_TYPE_MOBILE,
    LOGIN_LOG_TYPE_QRCODE,
    LOGIN_LOG_TYPE_SOCIAL,
    LOGIN_LOG_TYPE_USERNAME,
    LOGIN_RESULT_BAD_CREDENTIALS,
    LOGIN_RESULT_CAPTCHA_CODE_ERROR,
    LOGIN_RESULT_SUCCESS,
    LOGIN_RESULT_USER_DISABLED,
    MENU_TYPE_BUTTON,
    OAUTH2_CLIENT_ID_DEFAULT,
    SMS_SCENE_ADMIN_LOGIN,
    SMS_SCENE_ADMIN_RESET_PASSWORD,
    USER_MOBILE_NOT_EXISTS,
    USER_NOT_EXISTS,
)
from app.system.logger.login_log import LoginLogCreateReq, LoginLogService
from app.system.models.tables import MENU_ID_ROOT
from app.system.oauth2.token_service import AccessToken, OAuth2TokenService
from app.system.permission.service import PermissionService, enable_roles, filter_disable_menus
from app.system.social.schemas import AuthSocialLoginReqVO
from app.system.social.service import BindPurpose, SocialService
from app.system.user.service import AdminUserService

if TYPE_CHECKING:
    from app.system.auth.qrcode import AuthQrcodeService
    from app.system.sms.code import SmsCodeService
    from app.system.user.admin import UserAdminService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Client:
    """请求方信息，写登录日志用。operator 为请求携带的有效令牌对应的用户（审计字段 creator、updater），匿名为 None。"""

    ip: str
    user_agent: str
    operator: int | None


class AdminAuthService:
    def __init__(
        self,
        users: AdminUserService,
        tokens: OAuth2TokenService,
        login_logs: LoginLogService,
        permissions: PermissionService,
        captcha: CaptchaEngine,
        captcha_enable: bool,
        database: Database,
    ) -> None:
        self._db = database
        self._users = users
        self._tokens = tokens
        self._login_logs = login_logs
        self._permissions = permissions
        self._captcha = captcha
        self._captcha_enable = captcha_enable
        self._social: SocialService | None = None
        self._sms_codes: SmsCodeService | None = None
        self._user_admin: UserAdminService | None = None
        self._qrcodes: AuthQrcodeService | None = None

    async def _create_login_log(
        self,
        scope: TenantScope,
        client: Client,
        user_id: int | None,
        user_type: int,
        username: str,
        log_type: int,
        result: int,
        session: AsyncSession | None = None,
    ) -> None:
        """失败、登出日志单独提交；登录成功日志由 _create_token_after_login_success 放进签发事务。"""
        await self._login_logs.create_login_log(
            scope,
            LoginLogCreateReq(
                log_type=log_type,
                user_id=user_id,
                user_type=user_type,
                username=username,
                result=result,
                user_ip=client.ip,
                user_agent=client.user_agent,
                operator=client.operator,
            ),
            session,
        )

    async def login(self, scope: TenantScope, client: Client, req: AuthLoginReqVO) -> AuthLoginRespVO:
        """AdminAuthServiceImpl#login：验证码 → 账号密码 → 状态 → 记录日志并创建令牌。"""
        username = req.username or ""
        await self._validate_captcha(scope, client, req, username)
        user = await self._authenticate(scope, client, username, req.password or "")
        if req.social_type is not None:
            # 密码通过后绑定社交用户；可取用同一 code、state 的社交登录留下的接续记录
            # （python/AGENTS.md「社交登录的差异」）
            assert req.social_code is not None and req.social_state is not None
            await self._social_service().bind_social_user(
                scope,
                user["id"],
                USER_TYPE_ADMIN,
                req.social_type,
                req.social_code,
                req.social_state,
                client.operator,
                BindPurpose.LOGIN,
            )
        return await self._create_token_after_login_success(scope, client, user, username, LOGIN_LOG_TYPE_USERNAME)

    def set_social(self, social: SocialService) -> None:
        """社交服务（社交登录、登录时绑定）。"""
        self._social = social

    def _social_service(self) -> SocialService:
        if self._social is None:
            raise RuntimeError("社交服务未配置")
        return self._social

    def set_sms(self, codes: SmsCodeService, user_admin: UserAdminService) -> None:
        """短信验证码与用户管理（短信登录、找回密码；用户管理也用于注册）。"""
        self._sms_codes = codes
        self._user_admin = user_admin

    def _sms(self) -> tuple[SmsCodeService, UserAdminService]:
        if self._sms_codes is None or self._user_admin is None:
            raise RuntimeError("短信验证码服务未配置")
        return self._sms_codes, self._user_admin

    async def send_sms_code(self, scope: TenantScope, client: Client, req: AuthSmsSendReqVO) -> None:
        """AdminAuthServiceImpl#sendSmsCode：找回密码场景先做图形验证码校验（关闭验证码时跳过），再校验手机号对应的
        用户存在，然后发送验证码。"""
        assert req.mobile is not None and req.scene is not None
        codes, _ = self._sms()
        if req.scene == SMS_SCENE_ADMIN_RESET_PASSWORD and self._captcha_enable:
            if not req.captcha_verification:
                raise invalid_param("验证码不能为空")
            message = await self._captcha.verification(req.captcha_verification)
            if message is not None:
                raise ServiceException.of(AUTH_REGISTER_CAPTCHA_CODE_ERROR, message)
        if await self._users.get_user_by_mobile(scope, req.mobile) is None:
            raise ServiceException.of(AUTH_MOBILE_NOT_EXISTS)
        await codes.send_sms_code(scope, client.operator, req.mobile, req.scene, client.ip)

    async def sms_login(self, scope: TenantScope, client: Client, req: AuthSmsLoginReqVO) -> AuthLoginRespVO:
        """AdminAuthServiceImpl#smsLogin：使用验证码（单独提交，不随登录回滚）→ 按手机号取用户（不存在报
        1_002_003_003）→ 记录登录日志（类型 103，账号为手机号）并创建令牌。"""
        assert req.mobile is not None and req.code is not None
        codes, _ = self._sms()
        async with self._db.session() as session, session.begin():
            await codes.use_sms_code(
                session,
                scope,
                client.operator,
                mobile=req.mobile,
                code=req.code,
                scene=SMS_SCENE_ADMIN_LOGIN,
                used_ip=client.ip,
            )
        user = await self._users.get_user_by_mobile(scope, req.mobile)
        if user is None:
            raise ServiceException.of(USER_NOT_EXISTS)
        return await self._create_token_after_login_success(scope, client, user, req.mobile, LOGIN_LOG_TYPE_MOBILE)

    async def reset_password(
        self, scope: TenantScope, client: Client, request: OperateRequest, req: AuthResetPasswordReqVO
    ) -> None:
        """AdminAuthServiceImpl#resetPassword（@Transactional）：按手机号取用户（不存在报 1_002_003_010）→ 使用验证码
        → 更新密码，三步在同一事务；改密码失败时验证码不被消费。已有的令牌不吊销（同 Java）。请求带有效令牌时提交后写
        「重置用户密码」操作日志，匿名时不写。"""
        assert req.mobile is not None and req.code is not None and req.password is not None
        codes, user_admin = self._sms()
        async with self._db.session() as session, session.begin():
            found = await self._users.get_user_by_mobile(scope, req.mobile, session)
            if found is None:
                raise ServiceException.of(USER_MOBILE_NOT_EXISTS)
            await codes.use_sms_code(
                session,
                scope,
                client.operator,
                mobile=req.mobile,
                code=req.code,
                scene=SMS_SCENE_ADMIN_RESET_PASSWORD,
                used_ip=client.ip,
            )
            # 免登录接口没有登录用户，数据权限规则不生效
            record = await user_admin.update_user_password_in(
                session, scope, DataScope.ignore("找回密码"), client.operator, found["id"], req.password
            )
        await user_admin.dispatch_log(scope, request, record)

    async def register(
        self, scope: TenantScope, data: DataScope, client: Client, req: AuthRegisterReqVO
    ) -> AuthLoginRespVO:
        """AdminAuthServiceImpl#register：图形验证码（不通过报 1_002_000_008，不写登录日志）→ 注册用户 → 记录登录日志
        （类型 100，账号为请求的账号）并创建令牌。"""
        assert req.username is not None and req.nickname is not None and req.password is not None
        if self._user_admin is None:
            raise RuntimeError("用户管理服务未配置")
        await self._validate_register_captcha(req.captcha_verification)
        created = await self._user_admin.register_user(
            scope, data, client.operator, req.username, req.nickname, req.password
        )
        return await self._create_token_after_login_success(
            scope, client, created, req.username, LOGIN_LOG_TYPE_USERNAME
        )

    async def _validate_register_captcha(self, captcha_verification: str | None) -> None:
        """AdminAuthServiceImpl#validateCaptcha(AuthRegisterReqVO)：关闭验证码时跳过；开启时先按 CodeEnableGroup 校验
        非空，再做二次校验。"""
        if not self._captcha_enable:
            return
        if not captcha_verification:
            raise invalid_param("验证码不能为空")
        message = await self._captcha.verification(captcha_verification)
        if message is not None:
            raise ServiceException.of(AUTH_REGISTER_CAPTCHA_CODE_ERROR, message)

    def set_qrcode(self, qrcodes: AuthQrcodeService) -> None:
        """扫码登录的二维码存取。"""
        self._qrcodes = qrcodes

    def _qrcode_service(self) -> AuthQrcodeService:
        if self._qrcodes is None:
            raise RuntimeError("扫码登录服务未配置")
        return self._qrcodes

    async def create_auth_qrcode(self, scope: TenantScope) -> AuthQrcodeCreateRespVO:
        """AdminAuthQrcodeServiceImpl#createAuthQrcode。"""
        created = await self._qrcode_service().create_auth_qrcode(scope)
        return AuthQrcodeCreateRespVO(
            qrcode_id=created.qrcode_id,
            secret=created.secret,
            qr_content=created.qr_content,
            expires_in=created.expires_in,
        )

    async def confirm_auth_qrcode(self, scope: TenantScope, qrcode_id: str, user_id: int) -> None:
        """AdminAuthQrcodeServiceImpl#confirmAuthQrcode：登录用户确认。"""
        await self._qrcode_service().confirm_auth_qrcode(scope, qrcode_id, user_id)

    async def qrcode_login(self, scope: TenantScope, client: Client, req: AuthQrcodePollReqVO) -> AuthQrcodePollRespVO:
        """AdminAuthServiceImpl#qrcodeLogin（@DataPermission(enable = false)）：等待确认时只返回状态；已确认时二维码
        随领取删除，用户不存在报 1_002_003_003，否则记录登录日志（类型 105，账号为用户的账号）并创建令牌。"""
        assert req.qrcode_id is not None and req.secret is not None
        status, user_id = await self._qrcode_service().poll_auth_qrcode(scope, req.qrcode_id, req.secret)
        if user_id is None:
            return AuthQrcodePollRespVO(status=status)
        user = await self._users.get_user(scope, user_id)
        if user is None:
            raise ServiceException.of(USER_NOT_EXISTS)
        login = await self._create_token_after_login_success(
            scope, client, user, user["username"], LOGIN_LOG_TYPE_QRCODE
        )
        return AuthQrcodePollRespVO(status=status, login=login)

    async def social_authorize_url(self, scope: TenantScope, social_type: int, redirect_uri: str) -> str:
        """AdminAuthServiceImpl 经 SocialClientService#getAuthorizeUrl：管理员类型的社交客户端。"""
        return await self._social_service().get_authorize_url(scope, social_type, USER_TYPE_ADMIN, redirect_uri)

    async def social_login(self, scope: TenantScope, client: Client, req: AuthSocialLoginReqVO) -> AuthLoginRespVO:
        """AdminAuthServiceImpl#socialLogin：授权码换取社交用户 → 绑定的管理员（没有绑定报 1_002_000_005）→ 用户存在
        → 状态 → 记录登录日志（101，账号为用户名）并创建令牌。"""
        assert req.type is not None and req.code is not None and req.state is not None
        user_id = await self._social_service().get_social_user_by_code(
            scope, USER_TYPE_ADMIN, req.type, req.code, req.state
        )
        if user_id is None:
            raise ServiceException.of(AUTH_THIRD_LOGIN_NOT_BIND)
        user = await self._users.get_user(scope, user_id)
        if user is None:
            raise ServiceException.of(USER_NOT_EXISTS)
        return await self._create_token_after_login_success(
            scope, client, user, user["username"], LOGIN_LOG_TYPE_SOCIAL
        )

    async def _validate_captcha(self, scope: TenantScope, client: Client, req: AuthLoginReqVO, username: str) -> None:
        """开启验证码时先按 CodeEnableGroup 校验非空，再做二次校验；不通过时记 CAPTCHA_CODE_ERROR 日志。"""
        if not self._captcha_enable:
            return
        if not req.captcha_verification:
            raise invalid_param("验证码不能为空")
        message = await self._captcha.verification(req.captcha_verification)
        if message is None:
            return
        await self._create_login_log(
            scope, client, None, USER_TYPE_ADMIN, username, LOGIN_LOG_TYPE_USERNAME, LOGIN_RESULT_CAPTCHA_CODE_ERROR
        )
        raise ServiceException.of(AUTH_LOGIN_CAPTCHA_CODE_ERROR, message)

    async def _authenticate(self, scope: TenantScope, client: Client, username: str, password: str) -> RowMapping:
        user = await self._users.get_user_by_username(scope, username)
        if user is None:
            await self._create_login_log(
                scope, client, None, USER_TYPE_ADMIN, username, LOGIN_LOG_TYPE_USERNAME, LOGIN_RESULT_BAD_CREDENTIALS
            )
            raise ServiceException.of(AUTH_LOGIN_BAD_CREDENTIALS)
        if not await self._users.is_password_match(password, user["password"]):
            await self._create_login_log(
                scope,
                client,
                user["id"],
                USER_TYPE_ADMIN,
                username,
                LOGIN_LOG_TYPE_USERNAME,
                LOGIN_RESULT_BAD_CREDENTIALS,
            )
            raise ServiceException.of(AUTH_LOGIN_BAD_CREDENTIALS)
        await self._validate_user_status(scope, client, user, username, LOGIN_LOG_TYPE_USERNAME)
        return user

    async def _validate_user_status(
        self, scope: TenantScope, client: Client, user: Mapping[Any, Any], username: str, log_type: int
    ) -> None:
        if user["status"] != STATUS_DISABLE:
            return
        await self._create_login_log(
            scope, client, user["id"], USER_TYPE_ADMIN, username, log_type, LOGIN_RESULT_USER_DISABLED
        )
        raise ServiceException.of(AUTH_LOGIN_USER_DISABLED)

    async def _create_token_after_login_success(
        self, scope: TenantScope, client: Client, user: Mapping[Any, Any], username: str, log_type: int
    ) -> AuthLoginRespVO:
        """Java 先记成功日志（含更新最后登录信息）再签发令牌，签发失败时成功日志已落库。这里三步放进同一事务：先更新
        最后登录信息（排他锁锁住用户行），再签发（锁内复核状态），最后写成功日志；任何一步失败或请求被取消都整体
        回滚，不留成功日志、不改最后登录时间。锁内复核发现用户已停用时，另记一条 USER_DISABLED 失败日志。"""
        await self._validate_user_status(scope, client, user, username, log_type)
        try:
            async with self._db.session() as session, session.begin():
                await self._users.update_user_login(session, scope, user["id"], client.ip, client.operator)
                created = await self._tokens.issue_access_token(
                    session, scope, user["id"], USER_TYPE_ADMIN, OAUTH2_CLIENT_ID_DEFAULT, client.operator
                )
                await self._create_login_log(
                    scope, client, user["id"], USER_TYPE_ADMIN, username, log_type, LOGIN_RESULT_SUCCESS, session
                )
        except ServiceException as error:
            if error.code == AUTH_LOGIN_USER_DISABLED.code:
                await self._create_login_log(
                    scope, client, user["id"], USER_TYPE_ADMIN, username, log_type, LOGIN_RESULT_USER_DISABLED
                )
            raise
        await self._tokens.publish(created)
        return _login_resp(created)

    async def refresh_token(self, scope: TenantScope, client: Client, refresh_token: str) -> AuthLoginRespVO:
        """AdminAuthServiceImpl#refreshToken；请求带有效访问令牌时，新令牌的审计字段记该用户。"""
        created = await self._tokens.refresh_access_token(
            scope, refresh_token, OAUTH2_CLIENT_ID_DEFAULT, client.operator
        )
        return _login_resp(created)

    async def logout(
        self, scope: TenantScope, client: Client, access_token: str, log_type: int = LOGIN_LOG_TYPE_LOGOUT
    ) -> None:
        """AdminAuthServiceImpl#logout(token, logType)：令牌不存在时什么都不做；删除成功后按 log_type 记录登出日志
        （自己登出为 LOGOUT_SELF，管理后台删除令牌为 LOGOUT_DELETE），不更新用户的最后登录信息。"""
        removed = await self._tokens.remove_access_token(scope, access_token, client.operator)
        if removed is None:
            return
        username = ""
        if removed.user_type == USER_TYPE_ADMIN:
            user = await self._users.get_user(scope, removed.user_id)
            if user is not None:
                username = user["username"]
        await self._create_login_log(
            scope, client, removed.user_id, removed.user_type, username, log_type, LOGIN_RESULT_SUCCESS
        )

    async def get_permission_info(self, scope: TenantScope, user_id: int) -> AuthPermissionInfoRespVO | None:
        """AuthController#getPermissionInfo（@DataPermission(enable = false)）。用户不存在时返回 None。"""
        user = await self._users.get_user(scope, user_id)
        if user is None:
            return None
        user_vo = UserVO(
            id=user["id"],
            nickname=user["nickname"],
            avatar=user["avatar"],
            dept_id=user["dept_id"],
            username=user["username"],
            email=user["email"],
        )
        role_ids = await self._permissions.get_user_role_id_list_by_user_id(scope, user_id)
        if not role_ids:
            return AuthPermissionInfoRespVO(user=user_vo, roles=[], permissions=[], menus=[])
        roles = enable_roles(await self._permissions.get_role_list(scope, role_ids))
        menu_ids = await self._permissions.get_role_menu_list_by_role_id(scope, roles)
        menus = filter_disable_menus(await self._permissions.get_menu_list(menu_ids))
        return AuthPermissionInfoRespVO(
            user=user_vo,
            roles=_distinct(item["code"] for item in roles),
            permissions=_distinct(item["permission"] for item in menus),
            menus=build_menu_tree(menus),
        )


def _login_resp(created: AccessToken) -> AuthLoginRespVO:
    return AuthLoginRespVO(
        user_id=created.user_id,
        access_token=created.access_token,
        refresh_token=created.refresh_token,
        expires_time=created.expires_time,
    )


def _distinct(values: Iterable[str | None]) -> list[str]:
    """Java convertSet（HashSet，无序）：去掉 null（Oracle 的空串读出来就是 null），按首次出现顺序去重。"""
    return list(dict.fromkeys(value for value in values if value is not None))


def build_menu_tree(menus: Sequence[RowMapping]) -> list[MenuVO]:
    """AuthConvert#buildMenuTree：去掉按钮，按 sort 稳定排序，挂到父节点下；找不到父节点的丢弃。"""
    items = sorted((item for item in menus if item["type"] != MENU_TYPE_BUTTON), key=lambda item: item["sort"])
    ids = {item["id"] for item in items}
    for item in items:
        if item["parent_id"] != MENU_ID_ROOT and item["parent_id"] not in ids:
            logger.info("[buildRouterTree] 找不到父资源", extra={"id": item["id"], "parentId": item["parent_id"]})

    def children_of(parent: int, depth: int) -> list[MenuVO] | None:
        result: list[MenuVO] = []
        for item in items:
            if item["parent_id"] != parent or item["id"] == parent:
                continue
            result.append(
                MenuVO(
                    id=item["id"],
                    parent_id=item["parent_id"],
                    name=item["name"],
                    path=item["path"],
                    component=item["component"],
                    component_name=item["component_name"],
                    icon=item["icon"],
                    visible=bool(item["visible"]),
                    keep_alive=bool(item["keep_alive"]),
                    always_show=bool(item["always_show"]),
                    children=children_of(item["id"], depth + 1) if depth < len(items) else None,
                )
            )
        return result or None

    return children_of(MENU_ID_ROOT, 0) or []
