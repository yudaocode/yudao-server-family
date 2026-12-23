use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{Violations, not_empty, url};
use yudao_framework::web::jackson;

use super::client::read_string_list;
use crate::entity::{oauth2_access_token, oauth2_client};

/// Java `OAuth2ClientSaveReqVO`。含密钥，不派生 `Debug`。列表的 null 成员原样保留（JacksonTypeHandler 照写 `null`）。
///
/// 数值与列表字段按 Jackson 2.21.4 逐值绑定（`web::jackson`）：数值收小数时截断、越界为系统异常，列表收空白串时报
/// `请求参数类型错误:`，与 Java 实测一致；其余字段走通用绑定（`web::parse_json_body`）。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct OAuth2ClientSaveReqVo {
    #[serde(default, deserialize_with = "jackson::long")]
    pub id: Option<i64>,
    #[schema(required = true)]
    pub client_id: Option<String>,
    #[schema(required = true)]
    pub secret: Option<String>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub logo: Option<String>,
    pub description: Option<String>,
    #[serde(default, deserialize_with = "jackson::integer")]
    #[schema(required = true)]
    pub status: Option<i32>,
    #[serde(default, deserialize_with = "jackson::integer")]
    #[schema(required = true)]
    pub access_token_validity_seconds: Option<i32>,
    #[serde(default, deserialize_with = "jackson::integer")]
    #[schema(required = true)]
    pub refresh_token_validity_seconds: Option<i32>,
    #[serde(default, deserialize_with = "jackson::string_list")]
    #[schema(required = true)]
    pub redirect_uris: Option<Vec<Option<String>>>,
    #[serde(default, deserialize_with = "jackson::string_list")]
    #[schema(required = true)]
    pub authorized_grant_types: Option<Vec<Option<String>>>,
    #[serde(default, deserialize_with = "jackson::string_list")]
    pub scopes: Option<Vec<Option<String>>>,
    #[serde(default, deserialize_with = "jackson::string_list")]
    pub auto_approve_scopes: Option<Vec<Option<String>>>,
    #[serde(default, deserialize_with = "jackson::string_list")]
    pub authorities: Option<Vec<Option<String>>>,
    #[serde(default, deserialize_with = "jackson::string_list")]
    pub resource_ids: Option<Vec<Option<String>>>,
    pub additional_information: Option<String>,
}

impl Validate for OAuth2ClientSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("clientId", self.client_id.is_some(), "客户端编号不能为空")
            .check("secret", self.secret.is_some(), "客户端密钥不能为空")
            .check("name", self.name.is_some(), "应用名不能为空")
            .check("logo", self.logo.is_some(), "应用图标不能为空")
            .check("logo", url(self.logo.as_deref()), "应用图标的地址不正确")
            .check("status", self.status.is_some(), "状态不能为空")
            .check(
                "accessTokenValiditySeconds",
                self.access_token_validity_seconds.is_some(),
                "访问令牌的有效期不能为空",
            )
            .check(
                "refreshTokenValiditySeconds",
                self.refresh_token_validity_seconds.is_some(),
                "刷新令牌的有效期不能为空",
            )
            .check(
                "redirectUris",
                self.redirect_uris.is_some(),
                "可重定向的 URI 地址不能为空",
            )
            .check(
                "authorizedGrantTypes",
                self.authorized_grant_types.is_some(),
                "授权类型不能为空",
            );
        // `List<@NotEmpty @URL String>`：逐个成员校验
        for uri in self.redirect_uris.iter().flatten() {
            v.check(
                "redirectUris",
                not_empty(uri.as_deref()),
                "重定向的 URI 不能为空",
            )
            .check(
                "redirectUris",
                url(uri.as_deref()),
                "重定向的 URI 格式不正确",
            );
        }
        // `@AssertTrue isAdditionalInformationJson`：`StrUtil.isEmpty(..) || JsonUtils.isJson(..)`
        v.check(
            "additionalInformationJson",
            self.additional_information
                .as_deref()
                .is_none_or(|text| text.is_empty() || is_type_json(text)),
            "附加信息必须是 JSON 格式",
        );
        v.finish()
    }
}

/// hutool `JSONUtil.isTypeJSON`：按 `StrUtil.trim` 去掉首尾空白后以 `{`…`}` 或 `[`…`]` 包裹，只看首尾字符、不解析。
fn is_type_json(text: &str) -> bool {
    let trimmed = text.trim_matches(is_blank_char);
    let mut chars = trimmed.chars();
    matches!(
        (chars.next(), chars.next_back()),
        (Some('{'), Some('}')) | (Some('['), Some(']'))
    )
}

/// hutool `CharUtil.isBlankChar`：`Character.isWhitespace`、`Character.isSpaceChar`（Zs、Zl、Zp），
/// 以及 U+FEFF、U+202A、U+0000、U+3164、U+2800、U+200C、U+180E。
fn is_blank_char(c: char) -> bool {
    matches!(
        c,
        '\t'..='\r'
            | '\u{1c}'..='\u{1f}'
            | ' '
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
            | '\u{feff}'
            | '\u{202a}'
            | '\u{0}'
            | '\u{3164}'
            | '\u{2800}'
            | '\u{200c}'
            | '\u{180e}'
    )
}

/// Java `OAuth2ClientRespVO`（与 Java 一样返回密钥，供编辑表单回显）。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct OAuth2ClientRespVo {
    pub id: JsonLong,
    pub client_id: String,
    pub secret: String,
    pub name: String,
    pub logo: String,
    pub description: Option<String>,
    pub status: i32,
    pub access_token_validity_seconds: i32,
    pub refresh_token_validity_seconds: i32,
    pub redirect_uris: Option<Vec<Option<String>>>,
    pub authorized_grant_types: Option<Vec<Option<String>>>,
    pub scopes: Option<Vec<Option<String>>>,
    pub auto_approve_scopes: Option<Vec<Option<String>>>,
    pub authorities: Option<Vec<Option<String>>>,
    pub resource_ids: Option<Vec<Option<String>>>,
    pub additional_information: Option<String>,
    pub create_time: JsonDateTime,
}

impl From<oauth2_client::Model> for OAuth2ClientRespVo {
    fn from(m: oauth2_client::Model) -> Self {
        let id = m.id;
        let list = |column: &str, text: Option<&str>| read_string_list(id, column, text);
        Self {
            redirect_uris: list("redirect_uris", Some(&m.redirect_uris)),
            authorized_grant_types: list("authorized_grant_types", Some(&m.authorized_grant_types)),
            scopes: list("scopes", m.scopes.as_deref()),
            auto_approve_scopes: list("auto_approve_scopes", m.auto_approve_scopes.as_deref()),
            authorities: list("authorities", m.authorities.as_deref()),
            resource_ids: list("resource_ids", m.resource_ids.as_deref()),
            id: JsonLong(id),
            client_id: m.client_id,
            secret: m.secret,
            name: m.name,
            logo: m.logo,
            description: m.description,
            status: m.status.into(),
            access_token_validity_seconds: m.access_token_validity_seconds,
            refresh_token_validity_seconds: m.refresh_token_validity_seconds,
            additional_information: m.additional_information,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// Java `OAuth2AccessTokenRespVO`。含令牌，不派生 `Debug`。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct OAuth2AccessTokenRespVo {
    pub id: JsonLong,
    pub access_token: String,
    pub refresh_token: String,
    pub user_id: JsonLong,
    pub user_type: i32,
    pub client_id: String,
    pub create_time: JsonDateTime,
    pub expires_time: JsonDateTime,
}

impl From<oauth2_access_token::Model> for OAuth2AccessTokenRespVo {
    fn from(m: oauth2_access_token::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            access_token: m.access_token,
            refresh_token: m.refresh_token,
            user_id: JsonLong(m.user_id),
            user_type: m.user_type.into(),
            client_id: m.client_id,
            create_time: JsonDateTime(m.create_time),
            expires_time: JsonDateTime(m.expires_time),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::is_type_json;

    #[test]
    fn type_json_only_checks_trimmed_wrapping() {
        for text in [
            "{}",
            "[]",
            " {\"a\":1} ",
            "\u{3000}[1,2]\u{feff}",
            "{not json}",
            "[,]",
        ] {
            assert!(is_type_json(text), "{text:?}");
        }
        for text in ["", " ", "{", "]", "1", "\"x\"", "{]", "x{}", "\u{200b}{}"] {
            assert!(!is_type_json(text), "{text:?}");
        }
    }
}
