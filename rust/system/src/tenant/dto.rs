use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, length, not_empty, pattern};

use crate::entity::tenant;

/// Java `AppTenantRespVO`。
#[derive(Debug, Serialize, ToSchema)]
pub(super) struct AppTenantRespVo {
    #[schema(value_type = i64)]
    pub id: JsonLong,
    pub name: String,
}

/// Java `TenantRespVO`，字段顺序与 Java 一致；空值输出 `null`。
#[derive(Debug, Default, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct TenantRespVo {
    #[schema(value_type = Option<i64>)]
    pub id: Option<JsonLong>,
    pub name: Option<String>,
    pub contact_name: Option<String>,
    pub contact_mobile: Option<String>,
    pub status: Option<i32>,
    pub websites: Option<Vec<String>>,
    #[schema(value_type = Option<i64>)]
    pub package_id: Option<JsonLong>,
    #[schema(value_type = Option<i64>)]
    pub expire_time: Option<JsonDateTime>,
    pub account_count: Option<i32>,
    #[schema(value_type = Option<i64>)]
    pub create_time: Option<JsonDateTime>,
}

impl TenantRespVo {
    /// 登录前接口只返回编号和名称，其余字段为 `null`（Java `new TenantRespVO().setId().setName()`）。
    pub(super) fn full(tenant: tenant::Model) -> Self {
        Self {
            id: Some(JsonLong(tenant.id)),
            name: Some(tenant.name),
            contact_name: Some(tenant.contact_name),
            contact_mobile: tenant.contact_mobile,
            status: Some(tenant.status.into()),
            websites: tenant
                .websites
                .as_deref()
                .map(|text| split_websites(Some(text))),
            package_id: Some(JsonLong(tenant.package_id)),
            expire_time: Some(JsonDateTime(tenant.expire_time)),
            account_count: Some(tenant.account_count),
            create_time: Some(JsonDateTime(tenant.create_time)),
        }
    }

    pub(super) fn simple(tenant: &tenant::Model) -> Self {
        Self {
            id: Some(JsonLong(tenant.id)),
            name: Some(tenant.name.clone()),
            ..Self::default()
        }
    }
}

/// Hutool `CollUtil.join(websites, ",")`：`null` 成员写成文本 `null`。
pub(super) fn join_websites(websites: &[Option<String>]) -> String {
    websites
        .iter()
        .map(|website| website.as_deref().unwrap_or("null"))
        .collect::<Vec<_>>()
        .join(",")
}

/// StringListTypeHandler：逗号分隔，逐项 trim 并去掉空项。
pub(super) fn split_websites(text: Option<&str>) -> Vec<String> {
    text.unwrap_or_default()
        .split(',')
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(ToOwned::to_owned)
        .collect()
}

static USERNAME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^[a-zA-Z0-9]{4,30}$").expect("合法的正则"));

/// Java `TenantSaveReqVO`。`expireTime` 支持毫秒时间戳和日期时间字符串。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct TenantSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub contact_name: Option<String>,
    pub contact_mobile: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
    /// `List<String>`：成员可为 `null`（`CollUtil.join` 写成文本 `null`，查重时跳过）。
    pub websites: Option<Vec<Option<String>>>,
    #[schema(required = true)]
    pub package_id: Option<i64>,
    #[serde(
        default,
        deserialize_with = "yudao_framework::web::jackson::local_date_time"
    )]
    #[schema(required = true)]
    pub expire_time: Option<JsonDateTime>,
    #[schema(required = true)]
    pub account_count: Option<i32>,
    pub username: Option<String>,
    pub password: Option<String>,
}

impl Validate for TenantSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let username = self.username.as_deref();
        let mut v = Violations::new();
        v.check("name", self.name.is_some(), "租户名不能为空")
            .check("contactName", self.contact_name.is_some(), "联系人不能为空")
            .check("status", self.status.is_some(), "租户状态")
            .check(
                "packageId",
                self.package_id.is_some(),
                "租户套餐编号不能为空",
            )
            .check("expireTime", self.expire_time.is_some(), "过期时间不能为空")
            .check(
                "accountCount",
                self.account_count.is_some(),
                "账号数量不能为空",
            )
            .check(
                "username",
                pattern(username, &USERNAME),
                "用户账号由 数字、字母 组成",
            )
            .check(
                "username",
                length(username, 4, 30),
                "用户账号长度为 4-30 个字符",
            )
            .check(
                "password",
                length(self.password.as_deref(), 4, 16),
                "密码长度为 4-16 位",
            )
            .check(
                "usernameValid",
                self.id.is_some() || (not_empty(username) && not_empty(self.password.as_deref())),
                "用户账号、密码不能为空",
            );
        v.finish()
    }
}
