"""站内信模板、发送与消息，对应 Java NotifyTemplateServiceImpl、NotifySendServiceImpl、NotifyMessageServiceImpl。

system_notify_template 标注 @TenantIgnore，所有租户共用；system_notify_message 继承 BaseDO，按租户隔离，发送时写入
当前请求的租户。Java 按编码取模板时经 Redis 缓存（@Cacheable notify_template，模板的修改、删除清空整个缓存），这里
每次查库（与 Go 参照相同），经接口读写的结果相同（python/AGENTS.md 第 13 节）。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.common.pojo import PageParam, PageResult
from app.framework.common.util.json import from_body, write_json
from app.framework.db import Database, auto_id
from app.framework.security import USER_TYPE_ADMIN, USER_TYPE_MEMBER
from app.framework.tenant import TenantScope
from app.framework.web.params import TimeRange
from app.system.error_code import (
    NOTIFY_SEND_TEMPLATE_PARAM_MISS,
    NOTIFY_TEMPLATE_CODE_DUPLICATE,
    NOTIFY_TEMPLATE_NOT_EXISTS,
    STATUS_DISABLE,
)
from app.system.notify import repository
from app.system.notify.params import (
    decode_params,
    encode_params,
    format_notify_template_content,
    parse_template_content_params,
)
from app.system.notify.schemas import NotifyTemplateSaveReqVO


class TemplateParamsNullError(RuntimeError):
    """模板有参数而 templateParams 为 null，或模板的 params 列为 null：Java 遍历时空指针（系统异常）。"""


class LimitNegativeError(ValueError):
    """BaseMapperX#selectListLimitN 对负数抛 IllegalArgumentException（系统异常）。"""


class ReadIdsEmptyError(ValueError):
    """updateListRead 的 `in(id, ids)` 对空集合（`ids=`）生成 `IN ()`，数据库报语法错误（系统异常）。"""


def send_user_type(user_type: int) -> int:
    """NotifyTemplateController#sendNotify：只有会员（1）按会员发送，其它都按管理员。"""
    return USER_TYPE_MEMBER if user_type == USER_TYPE_MEMBER else USER_TYPE_ADMIN


class NotifyService:
    def __init__(self, database: Database) -> None:
        self._db = database

    # ========== 模板 ==========

    async def create_notify_template(self, operator: int | None, req: NotifyTemplateSaveReqVO) -> int:
        """NotifyTemplateServiceImpl#createNotifyTemplate：BeanUtils 同名复制（含 id），参数名从内容解析。"""
        assert req.code is not None and req.content is not None
        values = self._template_values(req)
        values |= auto_id(req.id)
        async with self._db.session() as session, session.begin():
            await self._validate_code_duplicate(session, None, req.code)
            return await repository.insert_template(session, values, self._db.now(), operator)

    async def update_notify_template(self, operator: int | None, req: NotifyTemplateSaveReqVO) -> None:
        """NotifyTemplateServiceImpl#updateNotifyTemplate：id 为 null 时 selectById 查不到，报模板不存在；remark 为
        null 时不写。"""
        assert req.code is not None
        async with self._db.session() as session, session.begin():
            if req.id is None or await repository.select_template_by_id(session, req.id) is None:
                raise ServiceException.of(NOTIFY_TEMPLATE_NOT_EXISTS)
            await self._validate_code_duplicate(session, req.id, req.code)
            await repository.update_template(session, req.id, self._template_values(req), self._db.now(), operator)

    @staticmethod
    def _template_values(req: NotifyTemplateSaveReqVO) -> dict[str, Any]:
        assert req.content is not None
        values: dict[str, Any] = {
            "name": req.name,
            "code": req.code,
            "type": req.type,
            "nickname": req.nickname,
            "content": req.content,
            "params": encode_params(parse_template_content_params(req.content)),
            "status": req.status,
        }
        if req.remark is not None:
            values["remark"] = req.remark
        return values

    async def delete_notify_template(self, operator: int | None, template_id: int) -> None:
        async with self._db.session() as session, session.begin():
            if await repository.select_template_by_id(session, template_id) is None:
                raise ServiceException.of(NOTIFY_TEMPLATE_NOT_EXISTS)
            await repository.delete_templates(session, [template_id], self._db.now(), operator)

    async def delete_notify_template_list(self, operator: int | None, ids: Sequence[int]) -> None:
        """NotifyTemplateServiceImpl#deleteNotifyTemplateList：deleteByIds，不校验存在；null 成员匹配不到行。"""
        async with self._db.session() as session, session.begin():
            await repository.delete_templates(session, ids, self._db.now(), operator)

    async def get_notify_template(self, template_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_template_by_id(session, template_id)

    async def get_notify_template_page(
        self, page: PageParam, code: str | None, name: str | None, status: int | None, create_time: TimeRange
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_template_page(session, page, code, name, status, create_time)

    async def get_notify_template_list_by_status(self, status: int) -> list[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_template_list_by_status(session, status)

    @staticmethod
    async def _validate_code_duplicate(session: AsyncSession, template_id: int | None, code: str) -> None:
        """validateNotifyTemplateCodeDuplicate：selectByCode（selectOne，多于一行按系统异常）。"""
        found = await repository.select_template_by_code(session, code)
        if found is not None and (template_id is None or found["id"] != template_id):
            raise ServiceException.of(NOTIFY_TEMPLATE_CODE_DUPLICATE, code)

    # ========== 发送 ==========

    async def send_single_notify(
        self,
        scope: TenantScope,
        operator: int | None,
        user_id: int,
        user_type: int,
        template_code: str,
        template_params: dict[str, Any] | None,
    ) -> int | None:
        """NotifySendServiceImpl#sendSingleNotify：模板关闭时不发送、返回 None；参数按模板内容里的参数名逐个校验不为
        null；内容按 StrUtil.format 格式化。templateParams 为 null 而模板有参数时 Java 空指针，没有参数时写库违反
        template_params 的 NOT NULL，都按系统异常。"""
        params = None if template_params is None else from_body(template_params)
        assert params is None or isinstance(params, dict)
        async with self._db.session() as session, session.begin():
            template = await repository.select_template_by_code(session, template_code)
            if template is None:
                raise ServiceException.of(NOTIFY_TEMPLATE_NOT_EXISTS)
            if template["status"] == STATUS_DISABLE:
                return None
            keys = decode_params(template["params"])
            if keys is None:
                raise TemplateParamsNullError(f"站内信模板 {template['id']} 的 params 为 null")
            for key in keys:
                if params is None:
                    raise TemplateParamsNullError(f"站内信模板 {template_code} 有参数，templateParams 为 null")
                # 历史数据里的 null 参数名：Map#get(null) 为 null，报「模板参数(null)缺失」
                if key is None or params.get(key) is None:
                    raise ServiceException.of(NOTIFY_SEND_TEMPLATE_PARAM_MISS, "null" if key is None else key)
            values: dict[str, Any] = {
                "user_id": user_id,
                "user_type": user_type,
                "template_id": template["id"],
                "template_code": template["code"],
                "template_type": template["type"],
                "template_nickname": template["nickname"],
                "template_content": format_notify_template_content(template["content"], params),
                "read_status": False,
            }
            # templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报 template_params 没有默认值
            if params is not None:
                values["template_params"] = write_json(params)
            return await repository.insert_message(session, scope, values, self._db.now(), operator)

    # ========== 站内信 ==========

    async def get_notify_message(self, scope: TenantScope, message_id: int) -> RowMapping | None:
        async with self._db.session() as session:
            return await repository.select_message_by_id(session, scope, message_id)

    async def get_notify_message_page(
        self,
        scope: TenantScope,
        page: PageParam,
        *,
        user_id: int | None,
        user_type: int | None,
        template_code: str | None,
        template_type: int | None,
        create_time: TimeRange,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_message_page(
                session,
                scope,
                page,
                user_id=user_id,
                user_type=user_type,
                template_code=template_code,
                template_type=template_type,
                create_time=create_time,
            )

    async def get_my_notify_message_page(
        self,
        scope: TenantScope,
        page: PageParam,
        *,
        read_status: bool | None,
        create_time: TimeRange,
        user_id: int,
        user_type: int,
    ) -> PageResult[RowMapping]:
        async with self._db.session() as session:
            return await repository.select_my_message_page(
                session,
                scope,
                page,
                read_status=read_status,
                create_time=create_time,
                user_id=user_id,
                user_type=user_type,
            )

    async def get_unread_notify_message_list(
        self, scope: TenantScope, user_id: int, user_type: int, size: int
    ) -> list[RowMapping]:
        """selectListLimitN：size 为负数时报错，为 0 时直接返回空列表。"""
        if size < 0:
            raise LimitNegativeError("limit 不能为负数")
        if size == 0:
            return []
        async with self._db.session() as session:
            return await repository.select_unread_list(session, scope, user_id, user_type, size)

    async def get_unread_notify_message_count(self, scope: TenantScope, user_id: int, user_type: int) -> int:
        async with self._db.session() as session:
            return await repository.select_unread_count(session, scope, user_id, user_type)

    async def update_notify_message_read(
        self,
        scope: TenantScope,
        operator: int | None,
        ids: Sequence[int],
        empty: bool,
        user_id: int,
        user_type: int,
    ) -> None:
        """updateListRead(ids, userId, userType)：只改当前用户未读的消息；null 成员匹配不到行，空集合按系统异常。"""
        if empty:
            raise ReadIdsEmptyError("标记已读的编号集合为空，生成的 IN () 语法错误")
        async with self._db.session() as session, session.begin():
            await repository.update_list_read(session, scope, ids, user_id, user_type, self._db.now(), operator)

    async def update_all_notify_message_read(
        self, scope: TenantScope, operator: int | None, user_id: int, user_type: int
    ) -> None:
        async with self._db.session() as session, session.begin():
            await repository.update_list_read(session, scope, None, user_id, user_type, self._db.now(), operator)
