from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.common.enums import STATUS_VALUES
from app.framework.common.util.collection import parse_long_set_keep_null
from app.framework.web.request import Int32, Int64, Int64List, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import (
    Email,
    InEnum,
    Length,
    Mobile,
    NotBlank,
    NotEmpty,
    NotNull,
    Pattern,
    Size,
    Url,
    assert_true,
)
from app.system.dept.schemas import DeptSimpleRespVO
from app.system.permission.schemas import RoleSimpleRespVO
from app.system.post.schemas import PostSimpleRespVO

PASSWORD_LENGTH = Length(4, 16, "密码长度为 4-16 位")


class UserSaveReqVO(ReqModel):
    """管理后台 - 用户创建/修改 Request VO。postIds 缺省与显式 null 都为 None；null 成员原样保留，由 service 处理。"""

    id: Annotated[int | None, Int64] = None
    username: Annotated[
        str | None,
        NotBlank("用户账号不能为空"),
        Pattern(r"^[a-zA-Z0-9]{4,30}$", "用户账号由 数字、字母 组成"),
        Size(30, "用户账号长度为 4-30 个字符", min=4),
    ] = None
    nickname: Annotated[str | None, Size(30, "用户昵称长度不能超过30个字符")] = None
    remark: str | None = None
    dept_id: Annotated[int | None, Int64] = None
    post_ids: Annotated[list[int | None] | None, Int64List] = None
    email: Annotated[str | None, Email("邮箱格式不正确"), Size(50, "邮箱长度不能超过 50 个字符")] = None
    mobile: Annotated[str | None, Mobile("手机号格式不正确")] = None
    sex: Annotated[int | None, Int32] = None
    avatar: str | None = None
    password: Annotated[str | None, PASSWORD_LENGTH] = None

    @assert_true("密码不能为空")
    def is_password_valid(self) -> bool:
        """修改时不需要传递；新增时必须传递非空的 password（ObjectUtil.isAllNotEmpty）。"""
        return self.id is not None or bool(self.password)

    def post_id_values(self) -> list[int] | None:
        """去掉 null 成员后的岗位编号；None 表示请求没有给出 postIds。"""
        return None if self.post_ids is None else [item for item in self.post_ids if item is not None]

    def post_ids_has_null(self) -> bool:
        return self.post_ids is not None and any(item is None for item in self.post_ids)


@dataclass(frozen=True, slots=True)
class UserImportExcelVO:
    """用户 Excel 导入的一行（Java UserImportExcelVO）。"""

    username: str | None = None
    nickname: str | None = None
    dept_id: int | None = None
    email: str | None = None
    mobile: str | None = None
    sex: int | None = None
    status: int | None = None


class UserImportRespVO(RespModel):
    """管理后台 - 用户导入 Response VO。failureUsernames 是 LinkedHashMap：按首次出现的顺序，同名再次失败时覆盖原因、
    位置不变（dict 的插入顺序相同）。"""

    create_usernames: list[str]
    update_usernames: list[str]
    failure_usernames: dict[str, str]


class UserUpdatePasswordReqVO(ReqModel):
    """管理后台 - 用户更新密码 Request VO。"""

    id: Annotated[int | None, Int64, NotNull("用户编号不能为空")] = None
    password: Annotated[str | None, NotEmpty("密码不能为空"), PASSWORD_LENGTH] = None


class UserUpdateStatusReqVO(ReqModel):
    """管理后台 - 用户更新状态 Request VO（status 另有 @InDict(common_status)，由 router 查字典校验）。"""

    id: Annotated[int | None, Int64, NotNull("角色编号不能为空")] = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空"), InEnum(STATUS_VALUES, "修改状态必须是 {value}")] = (
        None
    )


class UserProfileUpdateReqVO(ReqModel):
    """管理后台 - 用户个人信息更新 Request VO。"""

    nickname: Annotated[str | None, Size(30, "用户昵称长度不能超过 30 个字符")] = None
    email: Annotated[str | None, Email("邮箱格式不正确"), Size(50, "邮箱长度不能超过 50 个字符")] = None
    mobile: Annotated[str | None, Length(11, 11, "手机号长度必须 11 位")] = None
    sex: Annotated[int | None, Int32] = None
    avatar: Annotated[str | None, Url("头像地址格式不正确")] = None


class UserProfileUpdatePasswordReqVO(ReqModel):
    """管理后台 - 用户个人中心更新密码 Request VO。"""

    old_password: Annotated[str | None, NotEmpty("旧密码不能为空"), PASSWORD_LENGTH] = None
    new_password: Annotated[str | None, NotEmpty("新密码不能为空"), PASSWORD_LENGTH] = None


def _dept_name(row: RowMapping, depts: Mapping[int, RowMapping]) -> str | None:
    dept = depts.get(row["dept_id"]) if row["dept_id"] is not None else None
    return None if dept is None else str(dept["name"])


class UserRespVO(RespModel):
    id: int
    username: str | None
    nickname: str | None
    remark: str | None
    dept_id: int | None
    dept_name: str | None
    post_ids: list[int | None] | None
    email: str | None
    mobile: str | None
    sex: int | None
    avatar: str | None
    status: int
    login_ip: str | None
    login_date: datetime | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping, depts: Mapping[int, RowMapping]) -> UserRespVO:
        """UserConvert#convert(user, dept)。"""
        return cls(
            id=row["id"],
            username=row["username"],
            nickname=row["nickname"],
            remark=row["remark"],
            dept_id=row["dept_id"],
            dept_name=_dept_name(row, depts),
            post_ids=parse_long_set_keep_null(row["post_ids"]),
            email=row["email"],
            mobile=row["mobile"],
            sex=row["sex"],
            avatar=row["avatar"],
            status=row["status"],
            login_ip=row["login_ip"],
            login_date=row["login_date"],
            create_time=row["create_time"],
        )


class UserSimpleRespVO(RespModel):
    id: int
    nickname: str | None
    avatar: str | None
    sex: int | None
    dept_id: int | None
    dept_name: str | None

    @classmethod
    def of(cls, row: RowMapping, depts: Mapping[int, RowMapping]) -> UserSimpleRespVO:
        """UserConvert#convertSimpleList 的单个元素。"""
        # Java 查询整行时就解析 JSON 列，内容不合法时报错
        parse_long_set_keep_null(row["post_ids"])
        return cls(
            id=row["id"],
            nickname=row["nickname"],
            avatar=row["avatar"],
            sex=row["sex"],
            dept_id=row["dept_id"],
            dept_name=_dept_name(row, depts),
        )


class UserProfileRespVO(RespModel):
    id: int
    username: str | None
    nickname: str | None
    email: str | None
    mobile: str | None
    sex: int | None
    avatar: str | None
    login_ip: str | None
    login_date: datetime | None
    create_time: datetime | None
    roles: list[RoleSimpleRespVO]
    dept: DeptSimpleRespVO | None
    posts: list[PostSimpleRespVO] | None
