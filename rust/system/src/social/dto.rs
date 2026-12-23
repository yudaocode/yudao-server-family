use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, in_enum, not_empty};

use crate::entity::{social_client, social_user};
use crate::enums::social_type;

/// Java `UserTypeEnum`、`CommonStatusEnum` 的取值。
const USER_TYPES: [i32; 2] = [1, 2];
const COMMON_STATUSES: [i32; 2] = [0, 1];

/// `@InEnum(SocialTypeEnum.class) @NotNull` 的社交平台类型。
fn check_social_type(violations: &mut Violations, field: &'static str, value: Option<i32>) {
    if let Err(message) = in_enum(value, &social_type::ALL) {
        violations.check(field, false, message);
    }
    violations.check(field, value.is_some(), "社交平台的类型不能为空");
}

/// Java `SocialClientSaveReqVO`。含密钥，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SocialClientSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    pub social_type: Option<i32>,
    #[schema(required = true)]
    pub user_type: Option<i32>,
    #[schema(required = true)]
    pub client_id: Option<String>,
    #[schema(required = true)]
    pub client_secret: Option<String>,
    pub agent_id: Option<String>,
    pub public_key: Option<String>,
    #[schema(required = true)]
    pub status: Option<i32>,
}

impl Validate for SocialClientSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", self.name.is_some(), "应用名不能为空");
        check_social_type(&mut v, "socialType", self.social_type);
        v.check("userType", self.user_type.is_some(), "用户类型不能为空");
        if let Err(message) = in_enum(self.user_type, &USER_TYPES) {
            v.check("userType", false, message);
        }
        v.check("clientId", self.client_id.is_some(), "客户端编号不能为空")
            .check(
                "clientSecret",
                self.client_secret.is_some(),
                "客户端密钥不能为空",
            )
            .check("status", self.status.is_some(), "状态不能为空");
        if let Err(message) = in_enum(self.status, &COMMON_STATUSES) {
            v.check("status", false, message);
        }
        // `@AssertTrue isAgentIdValid`、`isPublicKeyValid`：`StrUtil.isEmpty`
        v.check(
            "agentIdValid",
            self.social_type != Some(social_type::WECHAT_ENTERPRISE)
                || not_empty(self.agent_id.as_deref()),
            "agentId 不能为空",
        )
        .check(
            "publicKeyValid",
            self.social_type != Some(social_type::ALIPAY_MINI_PROGRAM)
                || not_empty(self.public_key.as_deref()),
            "publicKey 不能为空",
        );
        v.finish()
    }
}

/// Java `SocialClientRespVO`（与 Java 一样返回密钥，供编辑表单回显）。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SocialClientRespVo {
    pub id: JsonLong,
    pub name: String,
    pub social_type: i32,
    pub user_type: i32,
    pub client_id: String,
    pub client_secret: String,
    pub agent_id: Option<String>,
    pub public_key: Option<String>,
    pub status: i32,
    pub create_time: JsonDateTime,
}

impl From<social_client::Model> for SocialClientRespVo {
    fn from(m: social_client::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            name: m.name,
            social_type: m.social_type.into(),
            user_type: m.user_type.into(),
            client_id: m.client_id,
            client_secret: m.client_secret,
            agent_id: m.agent_id,
            public_key: m.public_key,
            status: m.status.into(),
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// 授权码与 state 在提交给平台前限制长度（Java 不限制；表里这两列是 `varchar(256)`）。
pub(crate) const AUTH_PARAM_MAX_CHARS: usize = 256;
pub(crate) const AUTH_CODE_TOO_LONG: &str = "授权码长度不能超过 256 个字符";
pub(crate) const AUTH_STATE_TOO_LONG: &str = "state 长度不能超过 256 个字符";

pub(crate) fn within_auth_param_len(value: Option<&str>) -> bool {
    value.is_none_or(|value| value.chars().count() <= AUTH_PARAM_MAX_CHARS)
}

/// Java `SocialUserBindReqVO`。含授权码，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SocialUserBindReqVo {
    pub r#type: Option<i32>,
    #[schema(required = true)]
    pub code: Option<String>,
    #[schema(required = true)]
    pub state: Option<String>,
}

impl Validate for SocialUserBindReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        check_social_type(&mut v, "type", self.r#type);
        v.check("code", not_empty(self.code.as_deref()), "授权码不能为空")
            .check("state", not_empty(self.state.as_deref()), "state 不能为空")
            .check(
                "code",
                within_auth_param_len(self.code.as_deref()),
                AUTH_CODE_TOO_LONG,
            )
            .check(
                "state",
                within_auth_param_len(self.state.as_deref()),
                AUTH_STATE_TOO_LONG,
            );
        v.finish()
    }
}

/// Java `SocialUserUnbindReqVO`：接口参数没有 `@Valid`，不校验。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SocialUserUnbindReqVo {
    pub r#type: Option<i32>,
    pub openid: Option<String>,
}

impl Validate for SocialUserUnbindReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        Ok(())
    }
}

/// Java `SocialUserRespVO`。绑定列表只填编号、类型、openid、昵称、头像，其余输出 `null`（与 Java 一致）。
#[derive(Default, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct SocialUserRespVo {
    pub id: Option<JsonLong>,
    pub r#type: Option<i32>,
    pub openid: Option<String>,
    pub token: Option<String>,
    pub raw_token_info: Option<String>,
    pub nickname: Option<String>,
    pub avatar: Option<String>,
    pub raw_user_info: Option<String>,
    pub code: Option<String>,
    pub state: Option<String>,
    pub create_time: Option<JsonDateTime>,
    pub update_time: Option<JsonDateTime>,
}

impl SocialUserRespVo {
    /// `get-bind-list` 的精简信息。
    pub(super) fn brief(m: social_user::Model) -> Self {
        Self {
            id: Some(JsonLong(m.id)),
            r#type: Some(m.r#type.into()),
            openid: Some(m.openid),
            nickname: Some(m.nickname),
            avatar: m.avatar,
            ..Self::default()
        }
    }
}

impl From<social_user::Model> for SocialUserRespVo {
    fn from(m: social_user::Model) -> Self {
        Self {
            id: Some(JsonLong(m.id)),
            r#type: Some(m.r#type.into()),
            openid: Some(m.openid),
            // 不返回可复用的授权材料：令牌、授权码与 state 为 null，原始数据去掉凭据字段（Java 原样返回）
            token: None,
            raw_token_info: super::service::scrubbed_json(&m.raw_token_info),
            nickname: Some(m.nickname),
            avatar: m.avatar,
            raw_user_info: super::service::scrubbed_json(&m.raw_user_info),
            code: None,
            state: None,
            create_time: Some(JsonDateTime(m.create_time)),
            update_time: Some(JsonDateTime(m.update_time)),
        }
    }
}
