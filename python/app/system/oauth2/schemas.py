from __future__ import annotations

from datetime import datetime
from typing import Annotated

from sqlalchemy import RowMapping

from app.framework.common.util.text import is_type_json
from app.framework.web.request import Int32, Int64, NullableStringList, ReqModel
from app.framework.web.result import RespModel
from app.framework.web.validation import Each, NotEmpty, NotNull, Url, assert_true
from app.system.notify.params import decode_params

# 六个 List<String> 字段，对应 system_oauth2_client 的 JSON 数组列
LIST_FIELDS = (
    "redirect_uris",
    "authorized_grant_types",
    "scopes",
    "auto_approve_scopes",
    "authorities",
    "resource_ids",
)


class OAuth2ClientSaveReqVO(ReqModel):
    """管理后台 - OAuth2 客户端创建/修改 Request VO。列表字段的 null 成员原位保留（写库为 JSON 的 null）。"""

    id: Annotated[int | None, Int64] = None
    client_id: Annotated[str | None, NotNull("客户端编号不能为空")] = None
    secret: Annotated[str | None, NotNull("客户端密钥不能为空")] = None
    name: Annotated[str | None, NotNull("应用名不能为空")] = None
    logo: Annotated[str | None, NotNull("应用图标不能为空"), Url("应用图标的地址不正确")] = None
    description: str | None = None
    status: Annotated[int | None, Int32, NotNull("状态不能为空")] = None
    access_token_validity_seconds: Annotated[int | None, Int32, NotNull("访问令牌的有效期不能为空")] = None
    refresh_token_validity_seconds: Annotated[int | None, Int32, NotNull("刷新令牌的有效期不能为空")] = None
    redirect_uris: Annotated[
        list[str | None] | None,
        NullableStringList,
        NotNull("可重定向的 URI 地址不能为空"),
        Each((NotEmpty("重定向的 URI 不能为空"), Url("重定向的 URI 格式不正确"))),
    ] = None
    authorized_grant_types: Annotated[list[str | None] | None, NullableStringList, NotNull("授权类型不能为空")] = None
    scopes: Annotated[list[str | None] | None, NullableStringList] = None
    auto_approve_scopes: Annotated[list[str | None] | None, NullableStringList] = None
    authorities: Annotated[list[str | None] | None, NullableStringList] = None
    resource_ids: Annotated[list[str | None] | None, NullableStringList] = None
    additional_information: str | None = None

    @assert_true("附加信息必须是 JSON 格式")
    def is_additional_information_json(self) -> bool:
        """StrUtil.isEmpty(additionalInformation) || JsonUtils.isJson(additionalInformation)。"""
        return not self.additional_information or is_type_json(self.additional_information)


class OAuth2ClientRespVO(RespModel):
    id: int
    client_id: str | None
    secret: str | None
    name: str | None
    logo: str | None
    description: str | None
    status: int
    access_token_validity_seconds: int
    refresh_token_validity_seconds: int
    redirect_uris: list[str | None] | None
    authorized_grant_types: list[str | None] | None
    scopes: list[str | None] | None
    auto_approve_scopes: list[str | None] | None
    authorities: list[str | None] | None
    resource_ids: list[str | None] | None
    additional_information: str | None
    create_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> OAuth2ClientRespVO:
        """列表列按 JacksonTypeHandler 读取（NULL 为 null，历史数据里的数字、布尔转成字符串，不是数组按系统异常）。"""
        return cls(
            id=row["id"],
            client_id=row["client_id"],
            secret=row["secret"],
            name=row["name"],
            logo=row["logo"],
            description=row["description"],
            status=row["status"],
            access_token_validity_seconds=row["access_token_validity_seconds"],
            refresh_token_validity_seconds=row["refresh_token_validity_seconds"],
            redirect_uris=decode_params(row["redirect_uris"]),
            authorized_grant_types=decode_params(row["authorized_grant_types"]),
            scopes=decode_params(row["scopes"]),
            auto_approve_scopes=decode_params(row["auto_approve_scopes"]),
            authorities=decode_params(row["authorities"]),
            resource_ids=decode_params(row["resource_ids"]),
            additional_information=row["additional_information"],
            create_time=row["create_time"],
        )


class OAuth2AccessTokenRespVO(RespModel):
    id: int
    access_token: str | None
    refresh_token: str | None
    user_id: int
    user_type: int
    client_id: str | None
    create_time: datetime | None
    expires_time: datetime | None

    @classmethod
    def of(cls, row: RowMapping) -> OAuth2AccessTokenRespVO:
        return cls(
            id=row["id"],
            access_token=row["access_token"],
            refresh_token=row["refresh_token"],
            user_id=row["user_id"],
            user_type=row["user_type"],
            client_id=row["client_id"],
            create_time=row["create_time"],
            expires_time=row["expires_time"],
        )
