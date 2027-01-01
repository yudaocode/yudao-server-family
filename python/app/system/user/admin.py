"""用户管理与个人中心，对应 Java AdminUserServiceImpl 的管理部分。

与 Java 的差异（与 Go 参照一致）：
- 创建用户忽略请求里的 id（Java BeanUtils 复制后按显式主键插入）；
- 禁用、删除用户在 READ COMMITTED 事务里先锁用户行，再在同一事务里吊销令牌，提交后清令牌缓存（Java 吊销在
  事务里、缓存删除不重试）；
- 操作日志在事务提交后写入；模板变量全部为空串时不记录（mzt-biz-log LogRecordInterceptor#saveLog）；
- 不缓存（Java 用户无缓存，权限相关缓存见 permission.service）。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import bcrypt
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.enums import STATUS_DISABLE, STATUS_ENABLE
from app.framework.common.exception import ErrorCode, ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.common.util.collection import (
    dump_long_set,
    hash_set_order,
    parse_long_set,
    parse_long_set_keep_null,
)
from app.framework.common.util.text import is_blank
from app.framework.datapermission import DataScope
from app.framework.db import Database, auto_id, like_if_present
from app.framework.operatelog import Diff, OperateLogWriter, OperateRecord, OperateRequest, dispatch
from app.framework.tenant import TenantScope
from app.framework.web.params import LongList, TimeRange
from app.framework.web.validation import all_violations
from app.system.dept.service import DeptService
from app.system.dict.service import DictService
from app.system.enums import (
    DICT_TYPE_USER_SEX,
    LOG_USER_CREATE_SUB_TYPE,
    LOG_USER_DELETE_SUB_TYPE,
    LOG_USER_TYPE,
    LOG_USER_UPDATE_PASSWORD_SUB_TYPE,
    LOG_USER_UPDATE_SUB_TYPE,
    POST_NOT_FOUND,
    ROLE_CODE_SUPER_ADMIN,
    ROLE_CODE_TENANT_ADMIN,
    USER_ADMIN_NOT_ALLOW_DELETE,
    USER_ADMIN_NOT_ALLOW_DISABLE,
    USER_COUNT_MAX,
    USER_EMAIL_EXISTS,
    USER_IMPORT_INIT_PASSWORD,
    USER_IMPORT_LIST_IS_EMPTY,
    USER_MOBILE_EXISTS,
    USER_NOT_EXISTS,
    USER_PASSWORD_FAILED,
    USER_REGISTER_DISABLED,
    USER_USERNAME_EXISTS,
)
from app.system.models.tables import users
from app.system.oauth2.token_service import OAuth2TokenService
from app.system.permission.service import PermissionService
from app.system.post.service import PostService
from app.system.tenant import repository as tenant_repository
from app.system.user import repository
from app.system.user.schemas import (
    UserImportExcelVO,
    UserImportRespVO,
    UserProfileUpdatePasswordReqVO,
    UserProfileUpdateReqVO,
    UserSaveReqVO,
)
from app.system.user.service import AdminUserService

logger = logging.getLogger(__name__)

# AdminUserServiceImpl#validateUserForCreateOrUpdate 用 DataPermissionUtils.executeIgnore 包裹
VALIDATE_IGNORE = DataScope.ignore(
    "AdminUserServiceImpl#validateUserForCreateOrUpdate DataPermissionUtils.executeIgnore"
)
PROFILE_IGNORE = DataScope.ignore("UserProfileController#getUserProfile @DataPermission(enable = false)")

# AdminUserServiceImpl.USER_REGISTER_ENABLED_KEY
REGISTER_ENABLED_KEY = "system.user.register-enabled"
# AdminUserServiceImpl.USER_INIT_PASSWORD_KEY
INIT_PASSWORD_KEY = "system.user.init-password"

# 按参数键取参数值（ConfigApi#getConfigValueByKey），参数不存在时为 None；由装配方接到 infra 的参数配置
ConfigValueLoader = Callable[[str], Awaitable[str | None]]


class NullValueError(RuntimeError):
    """Java 在写库或缓存时遇到 null（NOT NULL 列、缓存键为 null、BCrypt 编码 null），按系统异常返回。"""


class TenantRequiredError(RuntimeError):
    """创建用户需要租户上下文，或当前租户不存在（TenantServiceImpl#handleTenantInfo 取不到租户）。"""


def encode_password(raw: str) -> bytes:
    """BCryptPasswordEncoder#encode：强度取 Java SecurityProperties#passwordEncoderLength 的默认值 4（9be291b8 的
    application.yaml 没有覆盖，YudaoSecurityAutoConfiguration 按它构造编码器），$2a$ 前缀与 Spring 默认版本一致。"""
    return bcrypt.hashpw(raw.encode("utf-8"), bcrypt.gensalt(rounds=4, prefix=b"2a"))


async def encode_password_async(raw: str) -> str:
    return (await asyncio.to_thread(encode_password, raw)).decode("ascii")


def _text(value: int | None) -> str | None:
    return None if value is None else str(value)


def _user_record(sub_type: str, biz_id: int, nickname: str, action: str, *extra: str) -> OperateRecord | None:
    """用户操作日志；模板里的变量全部为空串时 mzt 不记录。"""
    if nickname == "" and "".join(extra) == "":
        return None
    return OperateRecord(LOG_USER_TYPE, sub_type, biz_id, action)


def _subtract(a: Sequence[int], b: Sequence[int]) -> list[int]:
    excluded = set(b)
    return [item for item in a if item not in excluded]


def _should_skip_legacy_post_ids_log(stored: str | None, requested: Sequence[int] | None) -> bool:
    """复现 Java mzt-biz-log 对直接改库的 `post_ids` null 成员的失败边界。

    Java 的旧用户对象可能含有 null 岗位成员。请求未带岗位，或其它岗位发生增删时，
    差异函数会在日志异步解析阶段遇到空指针，业务更新已提交但这条日志不会写入。
    仅去掉 null、其它岗位不变时仍会写日志。
    """
    stored_posts = parse_long_set_keep_null(stored)
    if stored_posts is None or None not in stored_posts:
        return False
    if requested is None:
        return True
    non_null_stored = hash_set_order(item for item in stored_posts if item is not None)
    return non_null_stored != hash_set_order(requested)


class UserAdminService:
    def __init__(
        self,
        database: Database,
        users_service: AdminUserService,
        depts: DeptService,
        posts: PostService,
        permissions: PermissionService,
        dicts: DictService,
        tokens: OAuth2TokenService,
        logs: OperateLogWriter | None,
    ) -> None:
        self._db = database
        self._users = users_service
        self._depts = depts
        self._posts = posts
        self._permissions = permissions
        self._dicts = dicts
        self._tokens = tokens
        self._logs = logs
        self._config_value: ConfigValueLoader | None = None

    async def _dispatch(self, scope: TenantScope, request: OperateRequest, record: OperateRecord | None) -> None:
        if record is not None:
            await dispatch(self._logs, scope.tenant_id, request, record)

    # ---------- 创建、修改 ----------

    async def create_user(
        self, scope: TenantScope, data: DataScope, request: OperateRequest, req: UserSaveReqVO
    ) -> int:
        """AdminUserServiceImpl#createUser（@Transactional）：提交后写「创建用户」操作日志（昵称为空时不记录）。"""
        async with self._db.session() as session, session.begin():
            user_id, record = await self.create_user_in(session, scope, data, request.user_id, req)
        await self._dispatch(scope, request, record)
        return user_id

    async def create_user_in(
        self, session: AsyncSession, scope: TenantScope, data: DataScope, operator: int | None, req: UserSaveReqVO
    ) -> tuple[int, OperateRecord | None]:
        """AdminUserServiceImpl#createUser 的事务内部分：校验租户账号额度（计数受数据权限约束）与唯一性，插入用户和
        用户岗位，返回编号与「创建用户」操作日志（昵称为空时没有）。创建租户时在其事务里调用。"""
        await self._validate_account_count(session, scope, data)
        await self._validate_for_create_or_update(session, scope, None, req)
        if req.password is None:
            raise NullValueError("创建用户时 id 不为空跳过了密码校验，密码为 null（BCrypt 编码 null）")
        if req.nickname is None:
            raise NullValueError("system_users.nickname 不能为 null")
        if req.username is None:
            raise NullValueError("system_users.username 不能为 null")
        post_ids = req.post_id_values()
        values: dict[str, Any] = {
            "username": req.username,
            "password": await encode_password_async(req.password),
            "nickname": req.nickname,
            "status": STATUS_ENABLE,
            # BeanUtils 同名映射带上请求里的 id：正数时照写主键（创建租户时的管理员账号没有 id）
            **auto_id(req.id),
        }
        if post_ids is not None:
            values["post_ids"] = dump_long_set(post_ids)
        for column, value in (
            ("remark", req.remark),
            ("dept_id", req.dept_id),
            ("email", req.email),
            ("mobile", req.mobile),
            ("sex", req.sex),
            ("avatar", req.avatar),
        ):
            if value is not None:
                values[column] = value
        user_id = await repository.insert_user(session, scope, values, self._db.now(), operator)
        if post_ids:
            await self._posts.insert_user_posts(session, scope, operator, user_id, hash_set_order(post_ids))
        record = _user_record(LOG_USER_CREATE_SUB_TYPE, user_id, req.nickname, f"创建了用户【{req.nickname}】")
        return user_id, record

    def set_config_value(self, loader: ConfigValueLoader) -> None:
        """参数配置的取值（ConfigApi#getConfigValueByKey），注册开关用。"""
        self._config_value = loader

    async def register_user(
        self, scope: TenantScope, data: DataScope, operator: int | None, username: str, nickname: str, password: str
    ) -> dict[str, Any]:
        """AdminUserServiceImpl#registerUser：注册开关（参数 system.user.register-enabled）的值不是 "true" 时拒绝 →
        租户账号额度（计数受数据权限约束，匿名注册没有登录用户、不限范围）→ 账号唯一 → 插入开启状态的用户，不写操作
        日志。Java 不在事务里、每条语句各自提交；这里额度、唯一性与插入放在同一事务。返回的用户只带编号、账号、昵称与
        状态，供随后的登录使用。operator 为请求携带的有效令牌对应的用户（审计字段），匿名为 None。"""
        if self._config_value is None:
            raise RuntimeError("参数配置的取值未配置")
        if await self._config_value(REGISTER_ENABLED_KEY) != "true":
            raise ServiceException.of(USER_REGISTER_DISABLED)
        async with self._db.session() as session, session.begin():
            await self._validate_account_count(session, scope, data)
            await self._validate_for_create_or_update(session, scope, None, UserSaveReqVO(username=username))
            values: dict[str, Any] = {
                "username": username,
                "password": await encode_password_async(password),
                "nickname": nickname,
                "status": STATUS_ENABLE,
            }
            user_id = await repository.insert_user(session, scope, values, self._db.now(), operator)
        return {"id": user_id, "username": username, "nickname": nickname, "status": STATUS_ENABLE}

    async def _validate_account_count(self, session: AsyncSession, scope: TenantScope, data: DataScope) -> None:
        """TenantServiceImpl#handleTenantInfo + userMapper.selectCount()：租户内（受数据权限约束的）用户数达到账号额度
        时拒绝。"""
        if scope.tenant_id is None:
            raise TenantRequiredError("创建用户需要租户上下文")
        found = await tenant_repository.select_by_id(session, scope.tenant_id)
        if found is None:
            raise TenantRequiredError("当前租户不存在")
        count = await repository.scoped_count(session, scope, data)
        if count >= found["account_count"]:
            raise ServiceException.of(USER_COUNT_MAX, found["account_count"])

    async def _validate_for_create_or_update(
        self, session: AsyncSession, scope: TenantScope, user_id: int | None, req: UserSaveReqVO
    ) -> RowMapping | None:
        """AdminUserServiceImpl#validateUserForCreateOrUpdate（忽略数据权限）。"""
        old: RowMapping | None = None
        if user_id is not None:
            old = await repository.scoped_first(session, scope, VALIDATE_IGNORE, users.c.id == user_id)
            if old is None:
                raise ServiceException.of(USER_NOT_EXISTS)
        for column, value, code in (
            ("username", req.username, USER_USERNAME_EXISTS),
            ("mobile", req.mobile, USER_MOBILE_EXISTS),
            ("email", req.email, USER_EMAIL_EXISTS),
        ):
            await self._validate_unique(session, scope, VALIDATE_IGNORE, user_id, column, value, code)
        if req.dept_id is not None:
            await self._depts.validate_dept_list(session, scope, VALIDATE_IGNORE, [req.dept_id])
        if req.post_ids_has_null():
            # Java validatePostList 先遍历到 null（HashSet 里排第一），报「当前岗位不存在」
            raise ServiceException.of(POST_NOT_FOUND)
        await self._posts.validate_post_list(session, scope, req.post_id_values() or [])
        return old

    @staticmethod
    async def _validate_unique(
        session: AsyncSession,
        scope: TenantScope,
        data: DataScope,
        user_id: int | None,
        column: str,
        value: str | None,
        code: ErrorCode,
    ) -> None:
        """validateUsernameUnique、validateMobileUnique、validateEmailUnique：空白值跳过（StrUtil.isBlank）。"""
        if is_blank(value):
            return
        found = await repository.scoped_first(session, scope, data, users.c[column] == value)
        if found is not None and (user_id is None or found["id"] != user_id):
            raise ServiceException.of(code)

    async def update_user(
        self, scope: TenantScope, data: DataScope, request: OperateRequest, req: UserSaveReqVO
    ) -> None:
        """AdminUserServiceImpl#updateUser：不改密码；只写非 null 的字段（更新受数据权限约束，范围外的用户不更新但照常
        返回成功）；用户岗位按请求重建（postIds 为 null 时清空关联表，但不改 post_ids 列）；提交后写带字段差异的操作
        日志。"""
        record: OperateRecord | None = None
        async with self._db.session() as session, session.begin():
            old = await self._validate_for_create_or_update(session, scope, req.id, req)
            post_ids = req.post_id_values()
            if req.id is None or old is None:
                # updateById 的 id 为 null 时更新 0 行。按 user_id 为 null 查不到已有岗位，每次都全部插入；插入语句
                # 省略为 null 的 user_id，落库为列的默认值 0。之后 publishUserProfileUpdatedIfChanged 在昵称或头像非
                # null 时读 oldUser（null）的字段 NPE，岗位一起回滚；两者都为 null 时返回成功，不记操作日志
                if post_ids:
                    await self._posts.insert_user_posts(session, scope, request.user_id, 0, hash_set_order(post_ids))
                if req.nickname is not None or req.avatar is not None:
                    raise NullValueError("修改用户缺少编号，旧用户为 null（昵称、头像变化检查 NPE）")
                return
            values: dict[str, Any] = {}
            for column, value in (
                ("username", req.username),
                ("nickname", req.nickname),
                ("remark", req.remark),
                ("dept_id", req.dept_id),
                ("email", req.email),
                ("mobile", req.mobile),
                ("sex", req.sex),
                ("avatar", req.avatar),
            ):
                if value is not None:
                    values[column] = value
            if post_ids is not None:
                values["post_ids"] = dump_long_set(post_ids)
            await repository.scoped_update(session, scope, data, req.id, values, self._db.now(), request.user_id)
            await self._update_user_post(session, scope, request.user_id, req.id, post_ids or [])
            diff = await self._user_diff(session, scope, data, old, req)
            nickname = old["nickname"]
            if not _should_skip_legacy_post_ids_log(old["post_ids"], post_ids):
                record = _user_record(
                    LOG_USER_UPDATE_SUB_TYPE, req.id, nickname, f"更新了用户【{nickname}】: {diff}", diff
                )
        await self._dispatch(scope, request, record)

    async def _update_user_post(
        self, session: AsyncSession, scope: TenantScope, operator: int | None, user_id: int, post_ids: Sequence[int]
    ) -> None:
        """AdminUserServiceImpl#updateUserPost。"""
        current = hash_set_order(await self._posts.get_user_post_ids(session, scope, user_id))
        wanted = hash_set_order(post_ids)
        created = _subtract(wanted, current)
        removed = _subtract(current, wanted)
        if created:
            await self._posts.insert_user_posts(session, scope, operator, user_id, created)
        if removed:
            await self._posts.delete_user_posts(session, scope, user_id, removed)

    async def _user_diff(
        self, session: AsyncSession, scope: TenantScope, data: DataScope, old: RowMapping, req: UserSaveReqVO
    ) -> str:
        """UserSaveReqVO 上 @DiffLogField 字段的差异：部门显示部门名（受数据权限约束，查不到为空串），岗位显示岗位名，
        性别显示字典标签。"""

        async def dept_name(dept_id: int | None) -> str:
            if dept_id is None:
                return ""
            found = await self._depts.get_dept_map(scope, data, [dept_id], session)
            row = found.get(dept_id)
            return "" if row is None else str(row["name"])

        async def post_name(post_id: int) -> str:
            row = await self._posts.get_post_in(session, scope, post_id)
            return "" if row is None else str(row["name"])

        async def sex_label(value: str | None) -> str:
            if not value:
                return ""
            return await self._dicts.parse_dict_data_label(session, DICT_TYPE_USER_SEX, value) or ""

        old_sex, new_sex = _text(old["sex"]), _text(req.sex)
        old_posts = hash_set_order(parse_long_set(old["post_ids"]) or [])
        new_posts = hash_set_order(req.post_id_values() or [])
        added = [await post_name(item) for item in _subtract(new_posts, old_posts)]
        removed = [await post_name(item) for item in _subtract(old_posts, new_posts)]
        diff = (
            Diff()
            .scalar("username", "用户账号", old["username"], req.username)
            .scalar("nickname", "用户昵称", old["nickname"], req.nickname)
            .scalar("remark", "备注", old["remark"], req.remark)
            .scalar_shown(
                "deptId",
                "部门",
                _text(old["dept_id"]),
                _text(req.dept_id),
                await dept_name(old["dept_id"]),
                await dept_name(req.dept_id),
            )
            .collection("postIds", "岗位", added, removed)
            .scalar("email", "用户邮箱", old["email"], req.email)
            .scalar("mobile", "手机号码", old["mobile"], req.mobile)
            .scalar_shown("sex", "用户性别", old_sex, new_sex, await sex_label(old_sex), await sex_label(new_sex))
            .scalar("avatar", "用户头像", old["avatar"], req.avatar)
        )
        return diff.text()

    # ---------- 密码、状态、删除 ----------

    async def update_user_password(
        self, scope: TenantScope, data: DataScope, request: OperateRequest, user_id: int, password: str
    ) -> None:
        """AdminUserServiceImpl#updateUserPassword(id, password)：提交后写「重置用户密码」操作日志。"""
        async with self._db.session() as session, session.begin():
            record = await self.update_user_password_in(session, scope, data, request.user_id, user_id, password)
        await self._dispatch(scope, request, record)

    async def update_user_password_in(
        self,
        session: AsyncSession,
        scope: TenantScope,
        data: DataScope,
        operator: int | None,
        user_id: int,
        password: str,
    ) -> OperateRecord | None:
        """updateUserPassword 的事务内部分（短信找回密码时在其事务里调用）：返回「重置用户密码」操作日志，由调用方
        提交后经 dispatch_log 写入。"""
        found = await self._validate_user_exists(session, scope, data, user_id)
        encoded = await encode_password_async(password)
        await repository.scoped_update(session, scope, data, user_id, {"password": encoded}, self._db.now(), operator)
        nickname = found["nickname"]
        return _user_record(LOG_USER_UPDATE_PASSWORD_SUB_TYPE, user_id, nickname, f"重置了用户【{nickname}】的密码")

    async def dispatch_log(self, scope: TenantScope, request: OperateRequest, record: OperateRecord | None) -> None:
        """事务提交后写操作日志（匿名请求不写）。"""
        await self._dispatch(scope, request, record)

    @staticmethod
    async def _validate_user_exists(
        session: AsyncSession, scope: TenantScope, data: DataScope, user_id: int
    ) -> RowMapping:
        found = await repository.scoped_first(session, scope, data, users.c.id == user_id)
        if found is None:
            raise ServiceException.of(USER_NOT_EXISTS)
        return found

    async def _validate_user_not_admin(
        self, session: AsyncSession, scope: TenantScope, user_id: int, code: ErrorCode
    ) -> None:
        """AdminUserServiceImpl#validateUserNotAdmin：用户有超级管理员或租户管理员角色（不看角色状态）时拒绝。"""
        for row in await self._permissions.user_roles_in(session, scope, user_id):
            if row["code"] in (ROLE_CODE_SUPER_ADMIN, ROLE_CODE_TENANT_ADMIN):
                raise ServiceException.of(code)

    async def update_user_status(
        self, scope: TenantScope, data: DataScope, operator: int | None, user_id: int, status: int
    ) -> None:
        """AdminUserServiceImpl#updateUserStatus（READ COMMITTED）：禁用时校验不是管理员；用户行匹配且为禁用时在同一
        事务里吊销该用户的令牌（状态本来就是禁用的幂等请求也吊销），提交后清缓存。"""
        tokens: list[str] = []
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options={"isolation_level": "READ COMMITTED"})
            await self._validate_user_exists(session, scope, data, user_id)
            disable = status == STATUS_DISABLE
            if disable:
                await self._validate_user_not_admin(session, scope, user_id, USER_ADMIN_NOT_ALLOW_DISABLE)
            matched = await repository.scoped_lock(session, scope, data, user_id)
            await repository.scoped_update(session, scope, data, user_id, {"status": status}, self._db.now(), operator)
            if matched and disable:
                tokens = await self._tokens.remove_admin_user_tokens(session, scope, [user_id], operator)
        await self._tokens.uncache_after_commit(tokens)

    async def delete_user(self, scope: TenantScope, data: DataScope, request: OperateRequest, user_id: int) -> None:
        """AdminUserServiceImpl#deleteUser（READ COMMITTED）：删除成功时同一事务里吊销令牌；删除用户角色与用户岗位；
        提交后清缓存并写「删除用户」操作日志。"""
        tokens: list[str] = []
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options={"isolation_level": "READ COMMITTED"})
            found = await self._validate_user_exists(session, scope, data, user_id)
            await self._validate_user_not_admin(session, scope, user_id, USER_ADMIN_NOT_ALLOW_DELETE)
            if await repository.scoped_delete(session, scope, data, user_id, self._db.now(), request.user_id):
                tokens = await self._tokens.remove_admin_user_tokens(session, scope, [user_id], request.user_id)
            await self._permissions.process_user_deleted(session, scope, user_id)
            await self._posts.delete_user_posts(session, scope, user_id, None)
            nickname = found["nickname"]
            record = _user_record(LOG_USER_DELETE_SUB_TYPE, user_id, nickname, f"删除了用户【{nickname}】")
        # 清缓存与写操作日志作为同一个提交后任务依次执行：请求在清缓存时提前结束（客户端断开），日志照样写入
        await self._tokens.post_commit.run(self._after_user_deleted(scope, request, tokens, record))

    async def _after_user_deleted(
        self, scope: TenantScope, request: OperateRequest, tokens: list[str], record: OperateRecord | None
    ) -> None:
        await self._tokens.uncache_after_commit(tokens)
        await self._dispatch(scope, request, record)

    async def delete_user_list(self, scope: TenantScope, data: DataScope, operator: int | None, ids: LongList) -> None:
        """AdminUserServiceImpl#deleteUserList（READ COMMITTED）：先逐个校验不是管理员；按编号升序去重删除；只吊销实际
        删除的用户的令牌；没有操作日志。

        ids 含 null 成员时，Java 校验（null 没有角色，通过）、删除之后，在 processUserDeleted(null) 的
        @CacheEvict(key = "#userId") 上因缓存键为 null 抛 IllegalArgumentException，整体回滚、按系统异常返回。"""
        tokens: list[str] = []
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options={"isolation_level": "READ COMMITTED"})
            for user_id in ids.values:
                await self._validate_user_not_admin(session, scope, user_id, USER_ADMIN_NOT_ALLOW_DELETE)
            if ids.has_null:
                raise NullValueError("批量删除用户的编号含 null（缓存键为 null）")
            now = self._db.now()
            deleted = [
                user_id
                for user_id in sorted(set(ids.values))
                if await repository.scoped_delete(session, scope, data, user_id, now, operator)
            ]
            tokens = await self._tokens.remove_admin_user_tokens(session, scope, deleted, operator)
            for user_id in ids.values:
                await self._permissions.process_user_deleted(session, scope, user_id)
                await self._posts.delete_user_posts(session, scope, user_id, None)
        await self._tokens.uncache_after_commit(tokens)

    # ---------- 导入 ----------

    async def import_user_list(
        self,
        scope: TenantScope,
        data: DataScope,
        operator: int | None,
        rows: Sequence[UserImportExcelVO],
        update_support: bool,
    ) -> UserImportRespVO:
        """AdminUserServiceImpl#importUserList（READ COMMITTED 事务）：逐行按 UserSaveReqVO 校验（密码取初始密码），
        再校验手机、邮箱唯一与部门可用，不存在时插入、存在时按 updateSupport 更新非空字段；失败原因按用户名记录（校验
        失败且用户名为空白时按「第 N 行」）。禁用的用户在事务内吊销令牌，提交后清缓存。没有操作日志，不检查租户账号
        额度（Java 现状）。数据权限范围外已有同名账号时按「用户账号已经存在」记为失败，不插入重复账号（同 Go 参照）。

        初始密码在事务之前读取（参数配置另取连接）：Java 在事务里读，READ COMMITTED 下读到的同样是当时已提交的值。"""
        if not rows:
            raise ServiceException.of(USER_IMPORT_LIST_IS_EMPTY)
        if self._config_value is None:
            raise RuntimeError("参数配置的取值未配置")
        init_password = await self._config_value(INIT_PASSWORD_KEY)
        if not init_password:
            raise ServiceException.of(USER_IMPORT_INIT_PASSWORD)
        resp = UserImportRespVO(create_usernames=[], update_usernames=[], failure_usernames={})
        tokens: list[str] = []
        async with self._db.session() as session, session.begin():
            await session.connection(execution_options={"isolation_level": "READ COMMITTED"})
            disabled: list[int] = []
            for index, row in enumerate(rows, start=1):
                await self._import_user(
                    session, scope, data, operator, row, index, init_password, update_support, resp, disabled
                )
            if disabled:
                tokens = await self._tokens.remove_admin_user_tokens(session, scope, disabled, operator)
        await self._tokens.uncache_after_commit(tokens)
        return resp

    async def _import_user(
        self,
        session: AsyncSession,
        scope: TenantScope,
        data: DataScope,
        operator: int | None,
        row: UserImportExcelVO,
        index: int,
        init_password: str,
        update_support: bool,
        resp: UserImportRespVO,
        disabled: list[int],
    ) -> None:
        """导入一行：业务校验失败记入 resp；写库等其它错误照常抛出（整个事务回滚）。"""
        failures = resp.failure_usernames
        # 2.1.1 校验字段是否符合要求（BeanUtils.toBean(importUser, UserSaveReqVO.class).setPassword(initPassword)）
        req = UserSaveReqVO(
            username=row.username,
            nickname=row.nickname,
            dept_id=row.dept_id,
            email=row.email,
            mobile=row.mobile,
            sex=row.sex,
            password=init_password,
        )
        violations = all_violations(req)
        if violations:
            key = f"第 {index} 行" if is_blank(row.username) else str(row.username)
            failures[key] = ", ".join(violations)
            return
        assert row.username is not None  # 校验通过时非空白
        username = row.username
        # 2.1.2 手机、邮箱唯一与部门可用（Java 传入的 username、postIds 为 null）
        try:
            await self._validate_for_create_or_update(
                session, scope, None, UserSaveReqVO(mobile=row.mobile, email=row.email, dept_id=row.dept_id)
            )
        except ServiceException as error:
            failures[username] = error.msg
            return
        # 2.2.1 不存在时插入（selectByUsername 受数据权限约束）
        existing = await repository.scoped_first(session, scope, data, users.c.username == username)
        if existing is None:
            if await repository.scoped_first(session, scope, VALIDATE_IGNORE, users.c.username == username) is not None:
                failures[username] = USER_USERNAME_EXISTS.msg
                return
            values: dict[str, Any] = {
                "username": username,
                "password": await encode_password_async(init_password),
                "post_ids": dump_long_set([]),
            }
            # BeanUtils.toBean 后 MyBatis-Plus 插入跳过 null 字段（取列默认值；昵称为 null 时违反 NOT NULL）
            for column, value in (
                ("nickname", row.nickname),
                ("dept_id", row.dept_id),
                ("email", row.email),
                ("mobile", row.mobile),
                ("sex", row.sex),
                ("status", row.status),
            ):
                if value is not None:
                    values[column] = value
            await repository.insert_user(session, scope, values, self._db.now(), operator)
            resp.create_usernames.append(username)
            return
        # 2.2.2 已存在且不支持更新
        if not update_support:
            failures[username] = USER_USERNAME_EXISTS.msg
            return
        # 2.2.3 管理员不能禁用
        disable = row.status == STATUS_DISABLE
        if disable:
            try:
                await self._validate_user_not_admin(session, scope, existing["id"], USER_ADMIN_NOT_ALLOW_DISABLE)
            except ServiceException as error:
                failures[username] = error.msg
                return
        # 2.2.4 更新非空字段；updateById 的返回值是匹配的行数（加锁查询判断是否匹配）
        user_id = existing["id"]
        matched = await repository.scoped_lock(session, scope, data, user_id)
        updates: dict[str, Any] = {}
        for column, value in (
            ("username", row.username),
            ("nickname", row.nickname),
            ("dept_id", row.dept_id),
            ("email", row.email),
            ("mobile", row.mobile),
            ("sex", row.sex),
            ("status", row.status),
        ):
            if value is not None:
                updates[column] = value
        await repository.scoped_update(session, scope, data, user_id, updates, self._db.now(), operator)
        if matched and disable and user_id not in disabled:
            disabled.append(user_id)
        resp.update_usernames.append(username)

    # ---------- 查询 ----------

    async def get_user_page(
        self,
        scope: TenantScope,
        data: DataScope,
        page: PageParam,
        *,
        username: str | None,
        mobile: str | None,
        status: int | None,
        create_time: TimeRange,
        dept_id: int | None,
        role_id: int | None,
    ) -> PageResult[RowMapping]:
        """AdminUserServiceImpl#getUserPage：按角色筛选时先取角色的用户（没有时直接返回空页）；按部门筛选时包含子部门
        （子部门查询受数据权限约束）。"""
        user_ids: list[int] | None = None
        if role_id is not None:
            user_ids = await self._permissions.get_user_ids_by_role_id(scope, role_id)
            if not user_ids:
                return PageResult([], 0)
        async with self._db.session() as session:
            dept_ids: list[int] | None = None
            if dept_id is not None:
                children = await self._depts.get_child_dept_list(session, scope, data, [dept_id])
                dept_ids = [row["id"] for row in children] + [dept_id]
            return await repository.scoped_page(
                session,
                scope,
                data,
                page,
                username=username,
                mobile=mobile,
                status=status,
                create_time=create_time,
                dept_ids=dept_ids,
                user_ids=user_ids,
            )

    async def get_user_list(self, scope: TenantScope, data: DataScope, ids: Sequence[int]) -> list[RowMapping]:
        """AdminUserServiceImpl#getUserList(ids)。"""
        if not ids:
            return []
        async with self._db.session() as session:
            return await repository.scoped_list(session, scope, data, users.c.id.in_(list(ids)))

    async def get_user_list_by_status(
        self, scope: TenantScope, data: DataScope, status: int, dept_id: int | None
    ) -> list[RowMapping]:
        """AdminUserMapper#selectListByStatusAndDeptId。"""
        conditions = [users.c.status == status]
        if dept_id is not None:
            conditions.append(users.c.dept_id == dept_id)
        async with self._db.session() as session:
            return await repository.scoped_list(session, scope, data, *conditions)

    async def get_user_list_by_nickname(self, scope: TenantScope, data: DataScope, nickname: str) -> list[RowMapping]:
        """AdminUserMapper#selectListByNickname（likeIfPresent）。"""
        async with self._db.session() as session:
            return await repository.scoped_list(session, scope, data, like_if_present(users.c.nickname, nickname))

    async def get_user(self, scope: TenantScope, data: DataScope, user_id: int) -> RowMapping | None:
        """AdminUserServiceImpl#getUser（受数据权限约束）。"""
        async with self._db.session() as session:
            return await repository.scoped_first(session, scope, data, users.c.id == user_id)

    async def dept_map(self, scope: TenantScope, data: DataScope, rows: Sequence[RowMapping]) -> dict[int, RowMapping]:
        """用户的部门（DeptService#getDeptMap，受数据权限约束）。"""
        ids = [row["dept_id"] for row in rows if row["dept_id"] is not None]
        return await self._depts.get_dept_map(scope, data, ids)

    # ---------- 个人中心 ----------

    async def get_user_profile(
        self, scope: TenantScope, user_id: int
    ) -> tuple[RowMapping, list[RowMapping], RowMapping | None, list[RowMapping] | None]:
        """UserProfileController#getUserProfile（@DataPermission(enable = false)）：返回用户、角色、部门、岗位（没有
        岗位编号时为 None）。取不到登录用户时 Java NPE，按系统异常返回。"""
        async with self._db.session() as session:
            found = await repository.scoped_first(session, scope, PROFILE_IGNORE, users.c.id == user_id)
            if found is None:
                raise NullValueError("个人中心取不到登录用户")
            roles = await self._permissions.user_roles_in(session, scope, user_id)
            dept: RowMapping | None = None
            if found["dept_id"] is not None:
                depts = await self._depts.get_dept_map(scope, PROFILE_IGNORE, [found["dept_id"]], session)
                dept = depts.get(found["dept_id"])
            posts: list[RowMapping] | None = None
            post_ids = parse_long_set_keep_null(found["post_ids"])
            if post_ids:
                # 集合只有 null 成员也不算空：Java 照常查询，SQL 的 IN 匹配不到 null，得到空列表
                ids = [item for item in post_ids if item is not None]
                posts = await self._posts.get_post_list(scope, ids, session)
        return found, roles, dept, posts

    async def update_user_profile(
        self, scope: TenantScope, data: DataScope, user_id: int, req: UserProfileUpdateReqVO
    ) -> None:
        """AdminUserServiceImpl#updateUserProfile（受数据权限约束）。"""
        async with self._db.session() as session, session.begin():
            await self._validate_user_exists(session, scope, data, user_id)
            await self._validate_unique(session, scope, data, user_id, "email", req.email, USER_EMAIL_EXISTS)
            await self._validate_unique(session, scope, data, user_id, "mobile", req.mobile, USER_MOBILE_EXISTS)
            values = {
                column: value
                for column, value in (
                    ("nickname", req.nickname),
                    ("email", req.email),
                    ("mobile", req.mobile),
                    ("sex", req.sex),
                    ("avatar", req.avatar),
                )
                if value is not None
            }
            await repository.scoped_update(session, scope, data, user_id, values, self._db.now(), user_id)

    async def update_user_profile_password(
        self, scope: TenantScope, data: DataScope, user_id: int, req: UserProfileUpdatePasswordReqVO
    ) -> None:
        """AdminUserServiceImpl#updateUserPassword(id, reqVO)：校验旧密码后更新（受数据权限约束）。"""
        assert req.old_password is not None and req.new_password is not None
        async with self._db.session() as session, session.begin():
            found = await self._validate_user_exists(session, scope, data, user_id)
            if not await self._users.is_password_match(req.old_password, found["password"]):
                raise ServiceException.of(USER_PASSWORD_FAILED)
            encoded = await encode_password_async(req.new_password)
            await repository.scoped_update(
                session, scope, data, user_id, {"password": encoded}, self._db.now(), user_id
            )
